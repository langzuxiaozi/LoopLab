"""原生客户端回归。真实字节管道只在本进程内传递合成报文，不启动 Codex 或触碰设备。"""
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
from common import Problem, identifier
import native_rpc as rpc


def response(number, **result):
    return {"id": number, "result": result}


def notification(thread, method, **params):
    return {"method": method, "params": dict(threadId=thread, **params)}


class NativeTests(unittest.TestCase):
    def setUp(self):
        # 使用临时路径和临时会话号，避免断言依赖运行测试的真实桌面用户或当前工作目录。
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name).resolve()
        self.source = self.workspace / "旅行计划" / "业务"
        self.source.mkdir(parents=True)
        self.target = SimpleNamespace(root=Path("data/isolated"),
                                      c={"project": str(self.source.parent), "sourceRoot":str(self.source)})
        self.owner, self.turn = identifier(), identifier()
        self.entry = dict(command=str(rpc.ROOT / "Tools/loop-mcp"), env={"LOOPLAB_DATA": str(rpc.HOME)})
        self.client = rpc.NativeRPC(self.workspace, timeout=1)
        self.launch = self.enter_patch(patch.object(rpc.subprocess, "Popen"))

    def enter_patch(self, scope):
        """兼容系统 Python 3.9，测试异常退出时也恢复环境变量和进程工厂。"""
        self.addCleanup(scope.stop)
        return scope.start()

    def wire(self, *packets):
        # 预写小于管道容量的响应后关闭写端，读端可真实经历 select、多个粘包以及 EOF。
        raw = b"".join((json.dumps(p, ensure_ascii=False) + "\n").encode() for p in packets)
        self.assertLess(len(raw), 4096)
        reader, writer = os.pipe()
        self.stream = os.fdopen(reader, "rb", buffering=0)
        self.addCleanup(self.stream.close)
        with os.fdopen(writer, "wb") as output:
            output.write(raw)
        self.input = BytesIO()
        self.addCleanup(self.input.close)
        self.process = self.launch.return_value
        self.process.stdout, self.process.stdin = self.stream, self.input

    def requests(self):
        return [json.loads(line) for line in self.input.getvalue().splitlines()]

    def config(self, **overrides):
        return response(2, config={"mcp_servers": {"looplab": dict(self.entry, **overrides)}})

    def connected(self, thread=None, status="idle", cwd=None):
        return response(3, thread={"id": thread or self.owner, "status": {"type": status}},
                        cwd=cwd or str(self.source))

    def test_start_only_allows_five_tools_and_separates_host_identity(self):
        old = {key:identifier() for key in ("CODEX_THREAD_ID","LOOPLAB_NATIVE_SCOPE",
                                           "LOOPLAB_NATIVE_THREAD","LOOPLAB_SESSION")}
        self.enter_patch(patch.dict(os.environ,old))
        self.wire(response(1), self.config(), self.connected())
        with self.client as client:
            self.assertEqual(client.connect(self.target), self.owner)
            self.assertFalse(set(old).intersection(self.launch.call_args.kwargs["env"]))
            requests = self.requests()
            self.assertEqual([r["method"] for r in requests],
                             ["initialize", "initialized", "config/read", "thread/start"])
            self.assertEqual(requests[2]["params"]["cwd"], str(self.workspace))
            args = requests[3]["params"]
            self.assertEqual(args["cwd"], str(self.source))
            self.assertEqual(args["sandbox"], "workspace-write")
            server = args["config"]["mcp_servers"]["looplab"]
            self.assertEqual(args["config"]["sandbox_workspace_write"]["writable_roots"],[])
            self.assertNotIn("Editor.swift",args["developerInstructions"])
            self.assertEqual(server["tools"],{name:{"approval_mode":"approve"} for name in
                             ("quare_inbox_next","quare_inbox_progress","quare_inbox_resolve")})
            self.assertCountEqual(server["enabled_tools"], [
                "quare_status", "quare_inbox_next", "quare_inbox_progress", "quare_inbox_show",
                "quare_inbox_resolve"])
            self.assertEqual(server["env"]["LOOPLAB_NATIVE_SCOPE"], self.target.root.name)
            self.assertEqual(server["env"]["LOOPLAB_DATA"], str(rpc.HOME))
            self.assertNotIn("LOOPLAB_NATIVE_THREAD", server["env"])
        self.assertTrue(self.stream.closed and self.input.closed)

    def test_resume_reads_only_target_inventory_and_calls_status_on_same_thread(self):
        # 真实服务器回复可能还携带无关项目，客户端必须只选 looplab，并取结构化状态。
        selected = dict(name="looplab", runtimeStatus="connected", tools={"quare_status": {}})
        self.wire(response(1), self.config(), self.connected(),
                  response(4, data=[{"name": "elsewhere"}, selected]),
                  response(5, content=[{"type": "text", "text": "无关"}],
                           structuredContent={"state": "closed", "thisSession": True}))
        with self.client as client:
            self.assertEqual(client.connect(self.target, self.owner), self.owner)
            self.assertEqual(client.inventory(), selected)
            self.assertTrue(client.status()["thisSession"])
            resume, inventory, status = self.requests()[-3:]
            self.assertEqual([m["method"] for m in (resume, inventory, status)],
                             ["thread/resume", "mcpServerStatus/list", "mcpServer/tool/call"])
            for message in (resume, inventory, status):
                self.assertEqual(message["params"]["threadId"], self.owner)
            self.assertTrue(resume["params"]["excludeTurns"])
            env = resume["params"]["config"]["mcp_servers"]["looplab"]["env"]
            self.assertEqual(env["LOOPLAB_NATIVE_THREAD"], self.owner)
            self.assertEqual(inventory["params"]["serverName"], "looplab")
            self.assertEqual(status["params"]["tool"], "quare_status")
            self.assertEqual(status["params"]["server"], "looplab")

    def test_invalid_scope_or_untrusted_registration_never_starts_thread(self):
        for override in (dict(env={"LOOPLAB_DATA": "other"}), dict(command="/other"),
                         dict(enabled=False), dict(args=["extra"])):
            with self.subTest(change=list(override)):
                self.wire(response(1), self.config(**override))
                with rpc.NativeRPC(self.workspace) as client:
                    with self.assertRaises(Problem):
                        client.connect(self.target)
                    self.assertEqual(self.requests()[-1]["method"], "config/read")

    def test_resume_rejects_wrong_thread_invalid_id_active_or_changed_project(self):
        for result in (self.connected(identifier()), self.connected("invalid"), self.connected(status="active"),
                       self.connected(cwd=str(self.source.parent)), self.connected(status="systemError")):
            with self.subTest(result=result):
                self.wire(response(1), self.config(), result)
                with rpc.NativeRPC(self.workspace) as client:
                    with self.assertRaises(Problem):
                        client.connect(self.target, previous=self.owner)
                    self.assertEqual(self.requests()[-1]["method"], "thread/resume")

    def test_status_rejects_tool_failure_even_with_structured_content(self):
        for data in (dict(isError=True,structuredContent={"state":"empty"}),
                     dict(structuredContent={"state":"error"}), dict(structuredContent=None)):
            with self.subTest(data=data):
                self.wire(response(1),response(2,**data))
                with rpc.NativeRPC(self.workspace) as client, self.assertRaises(Problem):
                    client.status()

    def test_mixed_events_before_and_after_turn_start_do_not_cross_threads(self):
        # 先到的工具事件不能因 turn/start 尚未返回而丢失，其他线程、工具服务和用户文本不算证据。
        tool = dict(type="mcpToolCall", server="looplab", tool="quare_inbox_next",
                    status="completed", arguments={"note": "不应保存用户备注"})
        other = identifier()
        def item(thread, data):
            return notification(thread, "item/completed", turnId=self.turn, item=data)

        def end(thread, turn, status):
            return notification(thread, "turn/completed", turn={"id": turn, "status": status})

        self.wire(response(1), item(other, tool), item(self.owner, tool),
                  response(2, turn={"id": self.turn}), item(self.owner, dict(tool, server="other")),
                  item(self.owner, dict(type="agentMessage", text="不应保存模型回复")),
                  end(other, self.turn, "failed"), end(self.owner, identifier(), "failed"),
                  item(self.owner, dict(type="fileChange", status="completed")),
                  end(self.owner, self.turn, "completed"))
        observed, batch = [], identifier()
        with self.client as client:
            client.thread = self.owner
            turn = client.begin("$looplab " + batch, batch)
            self.assertEqual(turn, self.turn)
            request = self.requests()[-1]
            self.assertEqual(request["method"], "turn/start")
            self.assertEqual(request["params"]["clientUserMessageId"], batch)
            self.assertEqual(request["params"]["input"][0]["text"], "$looplab " + batch)
            client.complete(turn, on_event=observed.append)
        self.assertEqual([e[1] for e in observed if e[0] == "mcp"], ["quare_inbox_next"])
        self.assertEqual(observed[-1][:3], ("end", self.turn, "completed"))
        self.assertIn("edit", [e[0] for e in observed])
        self.assertNotIn("不应保存", repr(self.client.events))

    def test_interrupt_waits_for_own_turn_completion(self):
        # 结束通知可能先于 interrupt 的 JSON-RPC 响应到达。其他线程的同名回合不能解锁删除。
        end = dict(id=self.turn, status="interrupted")
        self.wire(response(1), notification(identifier(), "turn/completed", turn=end),
                  notification(self.owner, "turn/completed", turn=end), response(2))
        observed = []
        with self.client as client:
            client.thread = self.owner
            client.complete(self.turn, on_event=observed.append, should_stop=lambda: True)
            sent = [p for p in self.requests() if p.get("method") == "turn/interrupt"]
            self.assertEqual([p["params"] for p in sent], [dict(threadId=self.owner, turnId=self.turn)])
            self.assertEqual(observed, [("end", self.turn, "interrupted", "")])

    def test_interrupt_rpc_reply_alone_does_not_unlock(self):
        self.wire(response(1), response(2))
        with self.client as client:
            client.thread = self.owner
            with self.assertRaises(rpc.Problem):
                client.complete(self.turn, should_stop=lambda: True)

    def test_stop_preserves_matching_failure_event(self):
        self.wire(response(1), response(2),
                  notification(self.owner, "turn/completed", turn=dict(id=self.turn, status="failed")))
        observed = []
        with self.client as client:
            client.thread = self.owner
            client.complete(self.turn, on_event=observed.append, should_stop=lambda: True)
        self.assertEqual(observed[-1][:3], ("end", self.turn, "failed"))

    def test_approval_request_is_denied_even_during_an_outgoing_rpc(self):
        # 双向协议允许两端重用同一个编号。审批请求不能被误当成状态调用的响应。
        self.wire(response(1), {"id": 2, "method": "item/commandExecution/requestApproval",
                                "params": {"threadId": self.owner, "command": "不应记录"}},
                  response(2, structuredContent={"state": "empty"}))
        with self.client as client:
            client.thread = self.owner
            self.assertEqual(client.status()["state"], "empty")
            refusal = self.requests()[-1]
            self.assertEqual(refusal["id"], 2)
            self.assertIn("error", refusal)
            self.assertNotIn("result", refusal)
            self.assertNotIn("不应记录", repr(client.events))

    def test_failed_turn_and_missing_completion_are_never_success(self):
        self.wire(response(1), notification(self.owner, "turn/completed", turn={
            "id": self.turn, "status": "failed", "error": {"message": "模型错误"}}))
        with self.client as client:
            client.thread = self.owner
            with self.assertRaises(Problem):
                client.complete(self.turn)
            with self.assertRaises(Problem):
                client.complete(identifier())

    def test_partial_read_utf8_stays_intact_and_deadline_limits_wait(self):
        # 用小片段模拟图片行的分段读取，同时让中文字符跨越两个系统 read。
        packet = '{"text":"好"}\n{"id":2}\n'.encode()
        pivot = packet.index("好".encode()) + 1
        self.wire(response(1))
        with self.client as client, patch.object(client.poll, "select", return_value=[True]), \
                patch.object(rpc.os, "read", side_effect=[packet[:pivot], packet[pivot:]]) as read:
            self.assertEqual(client.receive(time.monotonic() + 1)["text"], "好")
            self.assertEqual(client.receive(time.monotonic() + 1), {"id": 2})
            with self.assertRaises(Problem):
                client.receive(time.monotonic() - 1)
            self.assertEqual(read.call_count, 2)

    def test_no_response_on_timeout_no_retry_and_no_hanging_child(self):
        self.wire(response(1))
        self.process.wait.side_effect = [subprocess.TimeoutExpired("mock", 4),
                                         subprocess.TimeoutExpired("mock", 3), 0]
        with self.client as client, patch.object(client.poll, "select", return_value=[]):
            with self.assertRaises(Problem):
                client.begin("仅一次", identifier())
            self.assertEqual([r["method"] for r in self.requests()].count("turn/start"), 1)
        self.process.terminate.assert_called_once()
        self.process.kill.assert_called_once()
        self.assertTrue(self.stream.closed and self.input.closed)

    def test_failed_initialization_closes_both_pipes(self):
        for packet in (response(99), {"id": 1, "error": {"code": -32001, "message": "繁忙"}}):
            with self.subTest(packet=packet):
                self.wire(packet)
                with self.assertRaises(Problem), rpc.NativeRPC(self.workspace):
                    self.fail("错误响应不得进入已连接状态")
                self.assertTrue(self.input.closed and self.stream.closed)

    def test_send_handles_partial_writes_and_reports_closed_pipe(self):
        # 写入端若被 OS 截断，需要先补齐剩余字节。返回 0 则不得无限空转。
        output = BytesIO()
        writer = Mock(side_effect=lambda view: output.write(view[:3]))
        self.client.process = SimpleNamespace(stdin=SimpleNamespace(write=writer))
        self.client.send({"name": "分片"})
        self.assertEqual(json.loads(output.getvalue()), {"name": "分片"})
        writer.side_effect = lambda view: 0
        with self.assertRaises(Problem):
            self.client.send({})
