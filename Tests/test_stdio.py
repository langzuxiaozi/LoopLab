"""MCP 传输回归。所有收件箱均为内存钩子或临时目录中的测试替身，不连接真实设备或账号。"""
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[1] / "Tools"
sys.path.insert(0, str(TOOLS))
import mcp_stdio as rpc


# 用完整的微型 PNG 检查 base64 往返，拒绝只有头或尾的截断文件。
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUB"
    "AScY42YAAAAASUVORK5CYII="
)
EXPECTED_NAMES = {
    "inbox_next", "inbox_progress", "inbox_resolve", "inbox_pending", "inbox_show",
    "inbox_sync", "status", "devices", "device_select", "install", "review_preview",
    "review_decide", "history", "archive", "send_control", "app_add", "app_manage",
    "settings", "agent", "conversations", "doctor", "storage",
}


def message(method, params=None, ident=1):
    packet = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        packet["params"] = params
    if ident is not None:
        packet["id"] = ident
    return packet


def hello(version=rpc.VERSIONS[-1]):
    return message("initialize", {"protocolVersion": version, "capabilities": {},
                                  "clientInfo": {"name": "LoopLabTest", "version": "1"}})


READY = message("notifications/initialized", ident=None)


def invoke(name="quare_status", args=None, thread=None):
    params = {"name": name, "arguments": {} if args is None else args}
    if thread is not None:
        params["_meta"] = {"threadId": thread}
    return message("tools/call", params, "req-2")


def exchange(*messages):
    """一次连续读写多条 stdio 消息；每条响应必须占一行且能独立解析。"""
    raw = b"".join((m if isinstance(m, bytes) else rpc.encode(m).encode()) + b"\n" for m in messages)
    output = BytesIO()
    rpc.serve(BytesIO(raw), output)
    return [json.loads(line) for line in output.getvalue().splitlines()]


class TransportTests(unittest.TestCase):
    def setUp(self):
        # 清理真实线程标识，仅为当前用例挂载测试分发器。
        self.dispatch = Mock(return_value=({"state": "ok", "line": "已就绪"}, []))
        for scope in (patch.dict(os.environ, {"CODEX_THREAD_ID": "", "LOOPLAB_NATIVE_SCOPE": "",
                                              "LOOPLAB_NATIVE_THREAD": ""}),
                      patch.dict(sys.modules, {"inbox": SimpleNamespace(dispatch=self.dispatch)})):
            scope.start()
            self.addCleanup(scope.stop)

    def test_protocol_negotiation_and_readiness(self):
        for v in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "unknown"):
            with self.subTest(version=v):
                before, ping, init, too_soon, after = exchange(
                    invoke(), message("ping", ident=0), hello(v), invoke(), READY, invoke())
                self.assertEqual(before["error"]["code"], -32002)
                self.assertEqual(ping, {"jsonrpc": "2.0", "id": 0, "result": {}})
                self.assertEqual(init["result"]["protocolVersion"], v if v != "unknown" else "2025-11-25")
                self.assertEqual(set(init["result"]["capabilities"]), {"tools", "prompts"})
                self.assertEqual(too_soon["error"]["code"], -32002)
                self.assertEqual(after["id"], "req-2")
                self.assertFalse(after["result"]["isError"])
        self.assertEqual(self.dispatch.call_count, 5)

    def test_prompt_and_tool_list_are_side_effect_free(self):
        _, listing, prompts, prompt, invalid = exchange(
            hello(), READY, message("tools/list"), message("prompts/list"),
            message("prompts/get", {"name": "quare", "arguments": {"app": "测试应用"}}),
            message("prompts/get", {"name": "unknown"}))
        tools = listing["result"]["tools"]
        self.assertEqual(len(tools), 22)
        self.assertEqual({t["name"] for t in tools}, {"quare_" + n for n in EXPECTED_NAMES})
        for tool in tools:
            schema = tool["inputSchema"]
            self.assertEqual(schema["type"], "object")
            self.assertFalse(schema["additionalProperties"])
            self.assertTrue(set(schema.get("required", [])) <= schema["properties"].keys())
        self.assertEqual([p["name"] for p in prompts["result"]["prompts"]], ["quare"])
        self.assertIn("测试应用", prompt["result"]["messages"][0]["content"]["text"])
        self.assertEqual(invalid["error"]["code"], -32602)
        self.dispatch.assert_not_called()

    def test_unanswered_notifications_and_invalid_rpc_never_trigger_dispatch(self):
        no_id = invoke()
        no_id.pop("id")
        malformed = dict(invoke(), id=True)
        responses = exchange(hello(), READY, message("notifications/cancelled", ident=None), no_id,
                             message("unknown"), malformed, invoke("unknown"),
                             invoke(args=[]), message("ping", ident=7))
        self.assertEqual([v["error"]["code"] for v in responses[1:-1]], [-32601, -32600, -32602, -32602])
        self.assertEqual(responses[-1]["id"], 7)
        self.dispatch.assert_not_called()

    def test_malformed_input_and_oversize_do_not_poison_next_line(self):
        bad = [b"{broken", b"\xff", b'{"v":NaN}', b'{"k":1,"k":2}', b'{"v":"\\ud800"}']
        tail = rpc.encode(invoke()).encode()
        items = exchange(hello(), READY, *bad, b" " * rpc.REQUEST_LIMIT + tail, message("ping", ident=9))
        self.assertEqual([v["error"]["code"] for v in items[1:-1]], [-32700] * len(bad) + [-32600])
        self.assertEqual(items[-1]["id"], 9)
        self.dispatch.assert_not_called()

    def test_schema_checks_lengths_types_arrays_and_unknown_keys(self):
        reply = {"id": "a", "as": "answered", "note": "已说明"}
        bad = [
            ("status", {"wait_seconds": True}, "invalidArguments"),
            ("status", {"wait_seconds": -1}, "invalidArguments"),
            ("inbox_next", {"take_over": "true"}, "invalidArguments"),
            ("inbox_next", {"bind_own": True}, "invalidArguments"),
            ("inbox_progress", {"id": "a", "send_id": "s", "step": "问" * 81}, "invalidStep"),
            ("inbox_resolve", dict(reply, note="x" * 301), "invalidReply"),
            ("inbox_resolve", dict(reply, revision=True), "invalidArguments"),
            ("inbox_resolve", dict(reply, changes=["a"] * 4), "invalidEvidence"),
            ("inbox_resolve", dict(reply, files=[1]), "invalidPaths"),
            ("review_decide", {"expected": False}, "invalidArguments"),
        ]
        for tool, args, code in bad:
            with self.subTest(tool=tool, code=code):
                response = exchange(hello(), READY, invoke("quare_" + tool, args))[-1]["result"]
                self.assertTrue(response["isError"])
                self.assertTrue(response["structuredContent"]["retryable"])
                self.assertEqual(response["structuredContent"]["code"], code)
        self.dispatch.assert_not_called()

    def test_session_resolution_rejects_impersonation_without_logging_secrets(self):
        os.environ["CODEX_THREAD_ID"] = "real-thread"
        calls = [invoke(thread="other"), invoke(args={"agent_session": "other"}),
                 invoke(thread="real-thread", args={"agent_session": "other"})]
        results = exchange(hello(), READY, *calls, invoke(thread="real-thread"))
        for reply in results[1:-1]:
            self.assertEqual(reply["result"]["structuredContent"]["code"], "otherSession")
            self.assertNotIn("real-thread", json.dumps(reply))
        self.dispatch.assert_called_once_with("quare_status", {}, "real-thread")

    def test_explicit_fallback_and_anonymous_sessions(self):
        exchange(hello(), READY, invoke(thread="via-meta"), invoke(args={"agent_session": "manual"}),
                 invoke(), invoke())
        exchange(hello(), READY, invoke())
        first, second, ephemeral, repeated, separate = [c.args[2] for c in self.dispatch.call_args_list]
        self.assertEqual((first, second), ("via-meta", "manual"))
        self.assertEqual(ephemeral, repeated)
        self.assertNotEqual(ephemeral, separate)

    def test_codex_turn_metadata_object_and_json_string_are_equivalent(self):
        # 兼容公开 Codex 使用的两种包装。即使 agent_session 是输入参数，
        # 也不得优先于宿主的线程身份；不合法的元数据不能触发任务。
        turn = {"thread_id": "codex-1", "turn_id": "single-turn"}
        def via(value, **args):
            packet = invoke(args=args)
            packet["params"]["_meta"] = {"x-codex-turn-metadata": value}
            return packet
        messages = [via(turn), via(json.dumps(turn)), via(turn, agent_session="another"),
                    via("broken"), via({"thread_id": True})]
        replies = exchange(hello(), READY, *messages)
        self.assertEqual([c.args[2] for c in self.dispatch.call_args_list], ["codex-1", "codex-1"])
        self.assertEqual(replies[3]["result"]["structuredContent"]["code"], "otherSession")
        self.assertEqual([r["error"]["code"] for r in replies[-2:]], [-32602, -32602])

    def test_host_sources_must_agree_even_when_thread_id_is_present(self):
        # 线程字段与回合元数据都存在时，同时核验两者。前一个字段不能掩盖后一个错误。
        def combined(turn):
            packet = invoke(thread="selected")
            packet["params"]["_meta"]["x-codex-turn-metadata"] = turn
            return packet
        invalid = [combined({"thread_id": "other"}), combined('{"thread_id":"other"}'),
                   combined({"thread_id": []}), combined(None), combined("{")]
        replies = exchange(hello(), READY, *invalid, combined('{"thread_id":"selected"}'))
        for reply in replies[1:-1]:
            self.assertEqual(reply["error"]["code"], -32602)
            self.assertNotIn("selected", json.dumps(reply))
        self.dispatch.assert_called_once_with("quare_status", {}, "selected")

    def test_auto_wake_requires_identity_from_host(self):
        # 手填 UUID 格式完全正确也不能代替宿主身份。未开启唤醒时仍允许兼容的手填会话。
        owner = "01234567-1234-4234-a123-012345678901"
        args = dict(from_command=True, action="bind", auto_wake=True)
        tool = "quare_conversations"
        replies = exchange(hello(), READY, invoke(tool, args), invoke(tool, dict(args, agent_session=owner)),
                           invoke(tool, args, owner), invoke(tool, dict(args, auto_wake=False, agent_session=owner)))
        for reply in replies[1:3]:
            self.assertEqual(reply["result"]["structuredContent"]["code"], "hostThreadRequired")
        self.assertEqual([call.args[2] for call in self.dispatch.call_args_list], [owner, owner])

    def test_native_listing_and_execution_exclude_unassigned_commands(self):
        os.environ.update(LOOPLAB_NATIVE_SCOPE="scope", CODEX_THREAD_ID="owner")
        allow = {"status", "inbox_next", "inbox_show", "inbox_progress", "inbox_resolve"}
        blocked = [invoke("quare_" + op) for op in EXPECTED_NAMES - allow]
        init, listing, prompts, *replies = exchange(hello(), READY, message("tools/list"),
                                                   message("prompts/get", {"name": "quare"}), *blocked)
        self.assertEqual(set(init["result"]["capabilities"]), {"tools"})
        self.assertEqual(prompts["error"]["code"], -32601)
        tools = {t["name"]: t["inputSchema"] for t in listing["result"]["tools"]}
        self.assertEqual(set(tools), {"quare_" + op for op in allow})
        self.assertEqual(tools["quare_inbox_next"]["required"], ["send_id"])
        for schema in tools.values():
            self.assertFalse({"take_over", "unassign", "from_command", "start_from_pending", "agent_session"}
                             & schema["properties"].keys())
        for reply in replies:
            self.assertEqual(reply["result"]["structuredContent"]["code"], "nativeRestricted")
        self.dispatch.assert_not_called()

    def test_native_thread_requires_host_identity_and_optional_pin(self):
        os.environ.update(LOOPLAB_NATIVE_SCOPE="only-this-project", LOOPLAB_NATIVE_THREAD="selected")
        # 即使预设了允许的线程，也要从本条请求或宿主环境取身份。上一次的调用不能替下一次背书。
        _, missing, wrong, ok, again = exchange(hello(), READY, invoke(), invoke(thread="other"),
                                               invoke(thread="selected"), invoke())
        for reply in (missing, again):
            self.assertEqual(reply["result"]["structuredContent"]["code"], "hostThreadRequired")
        self.assertEqual(wrong["result"]["structuredContent"]["code"], "otherSession")
        self.assertFalse(ok["result"]["isError"])
        self.dispatch.assert_called_once_with("quare_status", {}, "selected")

    def test_native_send_id_and_fields_checked_again_on_call(self):
        os.environ.update(LOOPLAB_NATIVE_SCOPE="scope", CODEX_THREAD_ID="owner")
        tool = "quare_inbox_next"
        forbidden = [invoke(tool), invoke(tool, {"send_id": " "}), invoke(tool, {"send_id": "s",
                                                                                  "agent_session": "owner"})]
        forbidden += [invoke(tool, {"send_id": "s", key: flag})
                      for key in ("take_over", "unassign", "from_command", "start_from_pending")
                      for flag in (True, False)]
        good = [invoke(tool, {"send_id": "s"}), invoke(tool, {"send_id": "s", "build_fixed": "retry"}),
                invoke("quare_inbox_progress", {"id": "i", "send_id": "s", "step": "核对文案"}),
                invoke("quare_inbox_show", {"id": "i", "send_id": "s"}),
                invoke("quare_inbox_resolve", {"id": "i", "send_id": "s", "as": "answered", "note": "已答复"})]
        replies = exchange(hello(), READY, *forbidden, *good)
        for reply in replies[1:1 + len(forbidden)]:
            self.assertEqual(reply["result"]["structuredContent"]["code"], "invalidArguments")
        self.assertEqual([call.args[0] for call in self.dispatch.call_args_list], [m["params"]["name"] for m in good])

    def test_images_and_text_agree_on_the_same_result(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, bad, link = root / "ok.png", root / "bad.png", root / "link.png"
            source.write_bytes(PNG)
            bad.write_bytes(PNG[:-1])
            link.symlink_to(source)
            self.dispatch.return_value = ({"state": "next", "line": "第一行\n第二行"},
                                          [bad, link, root / "missing.png"] + [source] * 9)
            value = exchange(hello(), READY, invoke())[-1]["result"]
            blocks = value["content"]
            self.assertEqual(len(blocks), 10)
            self.assertEqual(blocks[0]["text"], "第一行\n第二行")
            for block in blocks[1:-1]:
                self.assertEqual(block["mimeType"], "image/png")
                self.assertEqual(base64.b64decode(block["data"]), PNG)
            self.assertTrue(blocks[-1]["text"].startswith("QUARE data: "))
            decoded = json.loads(blocks[-1]["text"].removeprefix("QUARE data: "))
            self.assertEqual(decoded, value["structuredContent"])
            self.assertEqual(decoded["omittedImages"], 4)

    def test_business_failure_does_not_close_session(self):
        error = {"line": "本批已转交", "state": "error", "code": "handedOver", "retryable": False}
        self.dispatch.side_effect = [(error, []), ({"state": "empty"}, [])]
        _, failed, recovered = exchange(hello(), READY, invoke(), invoke())
        self.assertTrue(failed["result"]["isError"])
        self.assertEqual(failed["result"]["structuredContent"], error)
        self.assertEqual(recovered["result"]["structuredContent"]["state"], "empty")

    def test_missing_middle_image_retains_indices_and_does_not_change_originals(self):
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / "item.png"
            source.write_bytes(PNG)
            labels = [{"index": i, "id": str(i), "role": "crop"} for i in (1, 2, 3)]
            info = {"attachments": labels, "missing": [{"id": "1", "role": "before"}]}
            self.dispatch.return_value = (info, [source, Path(d) / "missing.png", source])
            result = exchange(hello(), READY, invoke())[-1]["result"]["structuredContent"]
            self.assertEqual(result["attachments"], [labels[0], dict(labels[2], index=2)])
            self.assertEqual(result["missing"], [{"id": "1", "role": "before"}, {"id": "2", "role": "crop"}])
            self.assertEqual(info["attachments"][2]["index"], 3)
            self.assertEqual(len(info["missing"]), 1)


class ClientTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        # 使用真实脚本启动子进程，单独准备分发替身，绝无可能导入用户的项目配置。
        for filename in ("mcp-call", "loop-mcp", "mcp_stdio.py", "mcp_release.py", "mcp_schema.py", "common.py"):
            shutil.copy(TOOLS / filename, root / filename)
        (root / "example.png").write_bytes(PNG)
        (root / "inbox.py").write_text(
            'from pathlib import Path\n'
            'def dispatch(name, args, session):\n'
            '    return {"state":"next","session":session,"params":args}, [Path(__file__).with_name("example.png")]\n')
        self.env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(root), "HOME": str(root),
                    "CODEX_THREAD_ID": "test-thread",
                    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONWARNINGS": "error"}

    def launch(self, *args, stdin=""):
        return subprocess.run([sys.executable, self.root / "mcp-call", *args],
                              cwd=self.root, env=self.env, input=stdin,
                              text=True, capture_output=True, timeout=20)

    def test_real_stdio_client_and_optional_images(self):
        out = self.root / "pictures"
        params = {"bundle": "测试", "from_command": True}
        response = self.launch("quare_inbox_next", "-", "--images", str(out), stdin=json.dumps(params))
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertEqual(json.loads(response.stdout), {"state": "next", "session": "test-thread",
                                                      "params": params, "images": 1})
        self.assertEqual((out / "01.png").read_bytes(), PNG)
        again = self.launch("quare_status", "--images", str(out))
        self.assertEqual(again.returncode, 2)
        self.assertEqual(json.loads(again.stderr)["code"], "clientError")
        self.assertEqual((out / "01.png").read_bytes(), PNG)

    def test_no_implicit_export_and_distinct_business_exit(self):
        before = set(self.root.iterdir())
        response = self.launch("quare_status")
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertEqual(json.loads(response.stdout)["images"], 1)
        self.assertEqual(set(self.root.iterdir()), before)
        conflict = self.launch("quare_status", '{"agent_session":"another-thread"}')
        self.assertEqual(conflict.returncode, 1)
        self.assertEqual(json.loads(conflict.stdout)["code"], "otherSession")
