"""会话层回归。每次 dispatch 都重新载入临时磁盘中的队列，模拟多次独立 MCP 调用。"""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from .test_pipeline import PNG, Sandbox
else:
    from test_pipeline import PNG, Sandbox

import agent
import common
import inbox
import sends
import target
import workflow


class SessionTests(Sandbox):
    def setUp(self):
        super().setUp()
        common.save(common.CONFIG, self.config)
        self.boot()
        self.owner, self.other = common.identifier(), common.identifier()
        # dispatch 每次重新构造 Target，因此只替换它的外部依赖，保留真实回执校验与文件传输。
        self.override(agent, "resolve", side_effect=AssertionError("绑定会话不得调用独立模型"))
        self.override(target, "settings", return_value={
            "PRODUCT_BUNDLE_IDENTIFIER": self.device.bundle, "FULL_PRODUCT_NAME": "Cart.app"
        })
        self.compiler = self.override(target, "compile_overlay", return_value=self.root / "Cart.app")
        self.launch = self.override(target.Target, "launch", side_effect=self.new_build)

    def new_build(self, _app):
        self.build = common.read(self.device.root / "attempt.json")["id"]
        (self.out / "ready.txt").write_text(self.build)

    def expect(self, op, state, session=None, **args):
        data, _ = inbox.dispatch("quare_" + op, args, session or self.owner)
        self.assertEqual(data["state"], state, data)
        return data

    def claim(self):
        self.expect("inbox_sync", "pending")
        return self.expect("inbox_next", "next", from_command=True)["send_id"]

    def phone_report(self, uid):
        return common.read(self.phone / "in" / (uid + ".json"))

    def capture(self, uid, number):
        # 安装回执和同页截图是两件事。没有这一轮的复拍，不能让手机进入验收。
        self.assertEqual(self.phone_report(uid)["state"], "waiting")
        (self.out / f"{uid}.{number}.after.png").write_bytes(PNG)
        self.expect("inbox_sync", "closed")
        self.assertEqual(self.phone_report(uid)["state"], "review")

    def test_binding_and_drafts_require_explicit_commands(self):
        uid = self.write_ticket("ask", sent=False)
        self.expect("inbox_sync", "empty")
        self.expect("inbox_next", "sendGone", send_id=common.identifier(), from_command=True)
        self.expect("inbox_next", "unsent")
        self.assertFalse(self.expect("status", "empty")["bound"])
        self.expect("inbox_next", "commandRequired", start_from_pending=True)
        self.assertEqual(self.report(uid)["state"], "draft")
        self.expect("inbox_next", "unsent", from_command=True)
        self.assertTrue(self.expect("status", "empty")["thisSession"])
        self.expect("inbox_next", "boundToOtherSession", self.other, from_command=True)
        self.expect("inbox_next", "assignedElsewhere", self.other, unassign=True, from_command=True)
        for retry in (True, False):
            with self.assertRaises(common.Problem):
                workflow.Queue(self.device).run(retry=retry)
        self.expect("inbox_next", "commandRequired", unassign=True)
        self.expect("inbox_next", "released", unassign=True, from_command=True)
        self.assertFalse(workflow.snapshot(self.config)["mcp"]["bound"])
        self.expect("inbox_next", "next", self.other, start_from_pending=True, from_command=True)
        self.assertEqual(self.report(uid)["state"], "working")

    def test_auto_wake_queues_only_frozen_id_once(self):
        # 唤醒消息不得包含来自设备的自由文本。模拟网络未确认时，重复同步也不能重复唤醒。
        self.write_ticket(note="来自设备的私人内容")
        with common.exclusive():
            inbox.bind(workflow.Queue(self.device), self.owner, auto=True)
        run = self.override(sends.subprocess, "run", return_value=SimpleNamespace(returncode=0, stderr=b"?"))
        batch = self.expect("inbox_sync", "queued")
        sid = batch["send_id"]
        self.assertTrue(batch["autoWake"])
        self.assertEqual(batch["notice"], "queuedResumeUnconfirmed")
        self.expect("inbox_sync", "queued")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], [
            "codex", "queue", "--thread", self.owner, "--resume", "--message", "$looplab " + sid])
        self.expect("inbox_next", "boundToOtherSession", self.other, send_id=sid)
        self.expect("inbox_next", "next", send_id=sid)
        self.assertTrue(self.expect("status", "working")["owned"])

    def test_active_owner_cannot_be_overwritten_by_another_thread(self):
        uid = self.write_ticket("ask")
        sid = self.claim()
        args = dict(id=uid, send_id=sid)
        reply = {**args, "as": "answered", "note": "按金额计算"}
        before = self.report(uid)
        self.expect("inbox_next", "busy", unassign=True, from_command=True)
        self.expect("inbox_next", "commandRequired", self.other, take_over=True)
        self.expect("inbox_next", "boundToOtherSession", self.other, send_id=sid)
        self.expect("inbox_progress", "otherSession", self.other, step="不是负责人", **args)
        self.expect("inbox_resolve", "otherSession", self.other, **reply)
        with self.assertRaises(common.Problem):
            workflow.Queue(self.device).install([])
        self.assertEqual(self.report(uid), before)
        # 经明确授权的转交应使旧持有者失去写权限，原批次仍只能被完成一次。
        self.expect("inbox_next", "next", self.other, take_over=True, from_command=True)
        self.expect("inbox_progress", "handedOver", step="过期操作", **args)
        self.expect("inbox_resolve", "handedOver", **reply)
        self.expect("inbox_resolve", "closed", self.other, **reply)
        self.assertEqual(len(self.report(uid)["rounds"]), 1)

    def test_progress_is_durable_and_validates_evidence_paths(self):
        uid = self.write_ticket()
        sid = self.claim()
        args = dict(id=uid, send_id=sid)
        self.expect("inbox_progress", "invalidStep", **args)
        for path in ("../App.swift", str(self.source), "Unknown.swift"):
            with self.subTest(path=path):
                self.expect("inbox_progress", "invalidPaths", files=[path], **args)
        self.expect("inbox_progress", "revisionChanged", revision=2, step="错误轮次", **args)
        step = "检查底部安全区域"
        with patch.object(target.Target, "push", side_effect=common.Problem("临时离线")):
            update = self.expect("inbox_progress", "working", step=step, files=["App.swift"], **args)
        self.assertFalse(update["synced"])
        self.assertNotEqual(self.phone_report(uid)["message"], step)
        offline = self.expect("status", "working")
        self.assertEqual(offline["step"], step)
        self.assertIn("临时离线", offline["syncError"])
        self.assertEqual(workflow.snapshot(self.config)["mcp"]["step"], step)
        self.assertIsNone(self.expect("inbox_sync", "working")["syncError"])
        self.assertIsNone(self.expect("status", "working")["syncError"])
        self.assertEqual(self.phone_report(uid)["message"], step)
        self.assertEqual(self.report(uid)["state"], "working")
        self.compiler.assert_not_called()

    def test_same_thread_return_new_round_and_replay_of_closed_request(self):
        uid = self.write_ticket()
        sid = self.claim()
        self.expect("inbox_progress", "working", id=uid, send_id=sid, files=["App.swift"])
        self.source.write_text("let padding = 12\n")
        first = dict(id=uid, send_id=sid, request_id=common.identifier(), revision=1,
                     note="留出安全区域", files=["App.swift"], **{"as": "fixed"})
        done = self.expect("inbox_resolve", "closed", **first)
        self.assertEqual(done["evidence"], "verified")
        self.assertEqual(done["installID"], self.build)
        self.expect("inbox_next", "installing")
        self.capture(uid, 1)
        self.decision(uid, 1, action="return", comment="再留 4 点")
        self.expect("inbox_sync", "pending")
        self.expect("inbox_next", "boundToOtherSession", self.other)
        second = self.expect("inbox_next", "next")
        sid2 = second["send_id"]
        self.assertNotEqual(sid, sid2)
        self.assertTrue(second["assigned"])
        item, = second["items"]
        self.assertEqual((item["revision"], item["request"]), (2, "再留 4 点"))
        self.assertEqual(item["rounds"][0]["reply"], first["note"])
        self.assertEqual([a["role"] for a in second["attachments"]], ["crop", "after-1"])
        # 旧批次重放只返回原回执。不能用第一轮的请求、进度或手机决定覆盖第二轮。
        replay = self.expect("inbox_resolve", "closed", **first)
        self.assertTrue(replay["replay"])
        self.assertEqual(replay["installID"], done["installID"])
        self.expect("inbox_progress", "notClaimed", id=uid, send_id=sid, step="旧步骤")
        self.expect("inbox_resolve", "revisionChanged", **dict(first, send_id=sid2, request_id="stale"))
        self.expect("inbox_progress", "working", id=uid, send_id=sid2, step="调整间距")
        report = self.phone_report(uid)
        self.assertEqual((report["pending"], report["message"]), ("再留 4 点", "调整间距"))
        self.assertEqual(len(report["rounds"]), 1)
        self.source.write_text("let padding = 16\n")
        self.expect("inbox_resolve", "closed", **dict(first, revision=2, send_id=sid2,
                                                     request_id=common.identifier(), note="已加宽"))
        self.capture(uid, 2)
        self.assertNotIn("pending", self.phone_report(uid))
        self.assertEqual([r["request"] for r in self.report(uid)["rounds"]], ["按钮被遮挡", "再留 4 点"])
        self.decision(uid, 2)
        self.expect("inbox_sync", "closed")
        self.assertEqual(self.report(uid)["state"], "accepted")
        self.assertEqual(self.launch.call_count, 2)

    def test_interrupted_before_install_requires_explicit_retry(self):
        uid = self.write_ticket()
        sid = self.claim()
        self.source.write_text("let padding = 20\n")
        reply = {"id": uid, "send_id": sid, "as": "fixed", "note": "调整间距"}
        # 模拟进程在写入答复之后、写入新包回执之前退出，磁盘上还保留上个版本的回执。
        with patch.object(workflow.Queue, "install", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                inbox.dispatch("quare_inbox_resolve", reply, self.owner)
        failed = self.expect("inbox_next", "buildFailed", send_id=sid)
        self.assertEqual(self.report(uid)["state"], "failed")
        self.compiler.assert_not_called()
        self.expect("inbox_next", "closed", send_id=sid, build_fixed=failed["buildFailureID"])
        self.assertEqual(len(self.report(uid)["rounds"]), 1)
        self.launch.assert_called_once()

    def test_interrupted_after_boot_reuses_persisted_receipt(self):
        uid = self.write_ticket()
        sid = self.claim()
        self.source.write_text("let padding = 20\n")
        reply = {"id": uid, "send_id": sid, "as": "fixed", "note": "调整间距"}
        # 设备已经启动，但批次尚未关闭。恢复时要关联新回执，杜绝重复安装。
        with patch.object(sends, "finish", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                inbox.dispatch("quare_inbox_resolve", reply, self.owner)
        closed = self.expect("inbox_next", "closed", send_id=sid)
        self.assertEqual(closed["installID"], self.build)
        self.assertTrue(self.expect("inbox_resolve", "closed", **reply)["replay"])
        self.assertEqual(len(self.report(uid)["rounds"]), 1)
        self.launch.assert_called_once()
        self.compiler.assert_called_once()

    def test_bound_session_receives_only_new_items_in_next_send(self):
        uid = self.write_ticket("ask")
        sid = self.claim()
        late = self.write_ticket("ask")
        self.expect("inbox_sync", "working")
        done = self.expect("inbox_resolve", "closed", id=uid, send_id=sid,
                           note="满额免运费", **{"as": "answered"})
        # 上一批只负责本次已冻结的请求。新标注通过单独的批次号继续。
        self.assertNotEqual(sid, done["nextSend"])
        more = self.expect("inbox_next", "next", send_id=done["nextSend"])
        self.assertEqual([item["id"] for item in more["items"]], [late])
        self.compiler.assert_not_called()

    def test_partial_batch_resumes_remaining_only_and_builds_once(self):
        fix, ask = self.write_ticket(), self.write_ticket("ask")
        sid = self.claim()
        self.source.write_text("let changed = 2\n")
        reply = {"id": fix, "as": "fixed", "send_id": sid, "note": "完成", "request_id": "fix-1"}
        self.expect("inbox_resolve", "working", **reply)
        self.assertTrue(self.expect("inbox_resolve", "working", **reply)["replay"])
        self.expect("inbox_resolve", "invalidReply", **dict(reply, note="改动已保存的答案"))
        self.expect("inbox_progress", "sendClosed", id=fix, send_id=sid, step="过期")
        late = self.write_ticket()
        self.expect("inbox_sync", "working")
        remaining = self.expect("inbox_next", "next", send_id=sid)
        self.assertEqual([item["id"] for item in remaining["items"]], [ask])
        self.assertEqual(self.report(fix)["state"], "building")
        self.expect("inbox_resolve", "notClaimed", **dict(reply, id=late, request_id="late"))
        self.compiler.assert_not_called()
        answer = {"id": ask, "as": "answered", "send_id": sid, "note": "满额免运费", "request_id": "ask-1"}
        self.expect("inbox_resolve", "closed", **answer)
        self.assertTrue(self.expect("inbox_resolve", "closed", **answer)["replay"])
        self.assertEqual(self.report(ask)["rounds"][0]["installID"], "")
        self.assertEqual(len(self.report(fix)["rounds"]), 1)
        self.assertEqual(self.report(late)["state"], "sent")
        self.compiler.assert_called_once()
        self.launch.assert_called_once()

    def test_request_id_is_idempotent_when_optional_send_id_is_omitted(self):
        uid = self.write_ticket("ask")
        sid = self.claim()
        reply = {"id": uid, "as": "answered", "request_id": "one", "note": "运费按总额计算"}
        self.expect("inbox_resolve", "closed", **reply)
        repeat = self.expect("inbox_resolve", "closed", **reply)
        self.assertTrue(repeat["replay"])
        self.assertEqual(repeat["send_id"], sid)
        self.assertEqual(len(self.report(uid)["rounds"]), 1)
        self.compiler.assert_not_called()

    def test_unversioned_old_ask_cannot_close_returned_round(self):
        uid = self.write_ticket("ask")
        self.claim()
        # 第一轮允许精简请求。退回后，延迟抵达的同一消息已无法证明自己属于第二轮。
        original = {"id": uid, "as": "answered", "note": "满额免运费"}
        self.expect("inbox_resolve", "closed", **original)
        self.decision(uid, 1, action="return", comment="具体门槛是多少？")
        self.expect("inbox_sync", "pending")
        second = self.expect("inbox_next", "next")
        self.assertEqual(second["items"][0]["revision"], 2)
        self.expect("inbox_resolve", "revisionChanged", **original)
        self.assertEqual(len(self.report(uid)["rounds"]), 1)
        self.assertEqual(self.phone_report(uid)["pending"], "具体门槛是多少？")
        self.expect("inbox_resolve", "closed", **dict(original, revision=2, note="满 50 元"))
        self.assertEqual(self.phone_report(uid)["rounds"][1]["reply"], "满 50 元")
        self.compiler.assert_not_called()

    def test_disconnect_after_boot_retries_transfer_without_reinstalling(self):
        uid = self.write_ticket()
        sid = self.claim()
        self.source.write_text("let changed = 2\n")
        reply = {"id": uid, "send_id": sid, "request_id": "fix", "as": "fixed", "note": "已调整"}
        push = target.Target.push

        def disconnect(device, reports, force=False):
            # 新进程已经确认启动，随后上传报告失败。不要把此故障误当作构建失败。
            if any(report["state"] == "waiting" for report in reports):
                raise common.Problem("安装后设备断开")
            return push(device, reports, force=force)

        with patch.object(target.Target, "push", disconnect):
            result = self.expect("inbox_resolve", "closed", **reply)
            self.assertEqual(result["installID"], self.build)
            self.assertEqual(self.expect("status", "closed")["syncError"], "安装后设备断开")
        self.assertTrue(self.expect("inbox_resolve", "closed", **reply)["replay"])
        self.expect("inbox_sync", "closed")
        self.assertEqual(self.phone_report(uid)["rounds"][0]["installID"], self.build)
        self.launch.assert_called_once()
        self.compiler.assert_called_once()

    def test_ask_cannot_claim_fix_or_install_source_edits(self):
        uid = self.write_ticket("ask")
        sid = self.claim()
        answer = {"id": uid, "send_id": sid, "as": "answered", "note": "满额免运费"}
        before = self.source.read_bytes()
        self.source.write_text("let changed = 2\n")
        self.expect("inbox_resolve", "invalidReply", **{**answer, "as": "fixed"})
        self.expect("inbox_resolve", "invalidEvidence", **answer)
        self.assertEqual(self.report(uid)["rounds"], [])
        self.source.write_bytes(before)
        closed = self.expect("inbox_resolve", "closed", **answer)
        self.assertEqual(closed["install"], "notRequired")
        self.assertEqual(self.phone_report(uid)["state"], "answered")
        self.compiler.assert_not_called()

    def test_last_reply_rechecks_earlier_fix_before_installation(self):
        uid, ask = self.write_ticket(), self.write_ticket("ask")
        sid = self.claim()
        before = self.source.read_bytes()
        fix = {"id": uid, "send_id": sid, "as": "fixed", "files": ["App.swift"], "note": "已调整"}
        self.expect("inbox_resolve", "invalidEvidence", **fix)
        self.source.write_text("let adjusted = 1\n")
        self.expect("inbox_resolve", "working", **fix)
        # 第一条答复与批次关闭之间，源文件可能被其他编辑器还原。
        self.source.write_bytes(before)
        self.expect("inbox_resolve", "invalidEvidence",
                    **{"id": ask, "send_id": sid, "as": "answered", "note": "满额免运费"})
        self.assertEqual(self.report(ask)["rounds"], [])
        self.compiler.assert_not_called()

    def test_build_fixed_retries_current_failure_only_without_new_reply(self):
        uid = self.write_ticket()
        sid = self.claim()
        before = self.source.read_bytes()
        self.source.write_text("let changed =\n")
        self.compiler.side_effect = common.Problem("模拟 Swift 编译失败")
        reply = {"id": uid, "send_id": sid, "as": "fixed", "note": "已修复", "request_id": "fix"}
        failure = self.expect("inbox_resolve", "buildFailed", **reply)
        token = failure["buildFailureID"]
        self.assertIn("模拟 Swift 编译失败", failure["diagnostics"])
        self.assertNotIn("模拟 Swift 编译失败", self.phone_report(uid)["message"])
        self.assertTrue(self.expect("inbox_resolve", "buildFailed", **reply)["replay"])
        self.expect("inbox_next", "revisionChanged", send_id=sid, build_fixed="stale")
        self.expect("inbox_next", "boundToOtherSession", self.other, send_id=sid, build_fixed=token)
        self.source.write_bytes(before)
        self.expect("inbox_next", "invalidEvidence", send_id=sid, build_fixed=token)
        self.compiler.assert_called_once()
        self.launch.assert_not_called()
        self.source.write_text("let changed = 2\n")
        self.compiler.side_effect = None
        final = self.expect("inbox_next", "closed", send_id=sid, build_fixed=token)
        self.assertEqual(final["install"], "installed")
        self.expect("inbox_next", "closed", send_id=sid, build_fixed=token)
        self.assertEqual(len(self.report(uid)["rounds"]), 1)
        self.assertEqual(self.compiler.call_count, 2)
        self.launch.assert_called_once()

    def test_build_progress_preserves_round_and_does_not_reopen_answered_ask(self):
        fix, ask = self.write_ticket(), self.write_ticket("ask")
        sid = self.claim()
        self.source.write_text("let changed =\n")
        self.expect("inbox_resolve", "working",
                    **{"id": ask, "send_id": sid, "as": "answered", "note": "满额免运费"})
        answered = self.phone_report(ask)
        self.compiler.side_effect = common.Problem("模拟编译失败")
        failed = self.expect("inbox_resolve", "buildFailed",
                             **{"id": fix, "send_id": sid, "as": "fixed", "note": "已调整"})
        # 修编译错误不增加回复轮次。已答复的 Ask 也绝不能随着同批代码被重新打开。
        self.expect("inbox_progress", "sendClosed", id=ask, send_id=sid, step="处理编译错误")
        self.assertEqual(self.phone_report(ask), answered)
        step = "修正第 1 轮编译错误"
        update, _ = inbox.dispatch("quare_inbox_progress", dict(id=fix, send_id=sid, step=step), self.owner)
        self.assertEqual(update["step"], step)
        report = self.phone_report(fix)
        self.assertEqual((report["state"], report["message"]), ("building", step))
        self.assertEqual(len(report["rounds"]), 1)
        detail = self.expect("inbox_show", "shown", id=fix)["items"][0]
        self.assertEqual(detail["revision"], 1)
        current = self.expect("status", "buildFailed")
        self.assertEqual(current["buildFailureID"], failed["buildFailureID"])
        self.compiler.assert_called_once()
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
