"""验收与会话控制回归。用真实的本地队列和图片协议，替换确认窗口、Xcode、终端和线程通知。"""
import copy
import json
from types import SimpleNamespace
import unittest

if __package__:
    from .test_pipeline import Sandbox
else:
    from test_pipeline import Sandbox

import common
import controls
import inbox
import mcp_schema
import sends
import workflow


class ControlsTests(Sandbox):
    def setUp(self):
        super().setUp()
        common.save(common.CONFIG, self.config)
        self.boot()
        self.owner, self.other = common.identifier(), common.identifier()
        # 默认未确认，只有特定测试显式模拟本人确认。Sandbox 也会禁止意外启动其他程序。
        self.panel = self.override(controls, "command", return_value="cancelled")
        self.notify = self.override(sends.subprocess, "run",
                                    return_value=SimpleNamespace(returncode=0, stderr=b""))

    def call(self, op, session=None, **args):
        name = "quare_" + op
        # 穿过参数检查，确保不是只有内部 Python 调用才可完成的场景。
        self.assertIsNone(mcp_schema.argument_problem(name, args), (op, args))
        return inbox.dispatch(name, args, session or self.owner)[0]

    def expect(self, op, state, session=None, **args):
        result = self.call(op, session, **args)
        self.assertEqual(result["state"], state, result)
        return result

    def answered(self, count=1):
        # 所有条目都从虚拟设备发出并实际经过领取和逐条答复，避免自行构造不可到达的队列状态。
        ids = [self.write_ticket("ask", note=f"第 {n} 条说明", created=10+n) for n in range(count)]
        self.expect("inbox_sync", "pending")
        sid = self.expect("inbox_next", "next", from_command=True)["send_id"]
        for n, uid in enumerate(ids, 1):
            self.expect("inbox_resolve", "closed" if n == count else "working",
                        **{"id": uid, "send_id": sid, "as": "answered", "note": f"答复 {n}"})
        return ids

    def preview(self, **args):
        return self.expect("review_preview", "preview", **args)["expected"]

    def decisions(self):
        return workflow.Queue(self.device).mcp.get("decisions", [])

    def test_preview_is_read_only_and_session_scope_cannot_be_changed(self):
        uid, = self.answered()
        file = self.device.root / "queue.json"
        before = file.read_bytes()
        preview = self.preview(id=uid, number=1, action="return", comment="还需要例子")
        self.assertEqual(file.read_bytes(), before)
        self.assertEqual(preview["session"], self.owner)
        self.assertEqual(preview["project"], self.device.root.name)
        self.assertEqual(preview["items"][0]["number"], 1)
        self.expect("review_decide", "commandRequired", expected=preview)
        self.expect("review_decide", "revisionChanged", self.other, expected=preview, from_command=True)
        for key, value in (("comment", "替换理由"), ("action", "accept"), ("project", "other")):
            with self.subTest(key=key):
                # 模拟预览后仍传原参数，却替换 expected 中的内容。
                self.expect("review_decide", "revisionChanged", expected=dict(preview, **{key: value}),
                            action="return", comment="还需要例子", from_command=True)
        for field, value in (("installID", common.identifier()), ("number", True),
                             ("number", 1.0), ("number", 2), ("state", "review")):
            changed = copy.deepcopy(preview)
            changed["items"][0][field] = value
            self.expect("review_decide", "revisionChanged", expected=changed, from_command=True)
        self.panel.assert_not_called()
        self.assertEqual(file.read_bytes(), before)

    def test_no_confirmation_cancellation_and_missing_gui_never_decide(self):
        uid, = self.answered()
        expected = self.preview(id=uid)
        for reply in ("cancelled", "", common.Problem("无可用窗口"), OSError("未能打开")):
            self.panel.side_effect = [reply]
            self.expect("review_decide", "confirmationUnanswered", expected=expected, from_command=True)
            self.assertEqual(self.report(uid)["state"], "answered")
            self.assertEqual(self.decisions(), [])
        self.assertEqual(self.panel.call_count, 4)

    def test_multi_selection_commits_once_and_preserves_unselected_items(self):
        first, other, last = self.answered(3)
        self.expect("review_preview", "invalidArguments", ids=[first, first])
        self.expect("review_preview", "invalidArguments", ids=[first, common.identifier()])
        expected = self.preview(ids=[last, first], action="accept")
        self.assertEqual([v["id"] for v in expected["items"]], [last, first])
        self.expect("review_decide", "revisionChanged", ids=[first, last], expected=expected, from_command=True)
        self.panel.return_value = "confirmed"
        self.expect("review_decide", "decided", expected=expected, from_command=True)
        self.assertEqual([self.report(i)["state"] for i in (first, other, last)],
                         ["accepted", "answered", "accepted"])
        self.assertEqual(self.decisions()[0]["expected"], expected)
        self.expect("review_decide", "revisionChanged", expected=expected, from_command=True)
        self.panel.assert_called_once()
        self.assertEqual(len(self.decisions()), 1)

    def test_phone_decision_during_confirmation_invalidates_entire_selection(self):
        first, second = self.answered(2)
        selection = self.preview(ids=[first, second])
        # 模拟确认面板打开期间用户已在手机退回其中一条。原批次不可只提交一半。
        def phone_return(*_args, **_kwargs):
            with common.exclusive():
                self.decision(second, 1, action="return", comment="在手机追加的理由")
            return "confirmed"

        self.panel.side_effect = phone_return
        self.expect("review_decide", "revisionChanged", expected=selection, from_command=True)
        self.assertEqual(self.report(first)["state"], "answered")
        self.assertEqual(self.report(second)["state"], "sent")
        self.assertEqual(self.report(second)["pending"], "在手机追加的理由")
        self.assertFalse(self.decisions())

    def test_binding_transfer_while_waiting_rejects_old_owner(self):
        uid, = self.answered()
        selection = self.preview(id=uid)

        def new_owner(*_args, **_kwargs):
            # 等人确认时必须允许别的线程同步。重新取得锁后原窗口不能越权验收。
            self.expect("conversations", "released", action="release", from_command=True)
            self.call("conversations", self.other, action="bind", from_command=True)
            return "confirmed"

        self.panel.side_effect = new_owner
        result = self.call("review_decide", expected=selection, from_command=True)
        self.assertIn(result["state"], ("boundToOtherSession", "revisionChanged"), result)
        self.assertEqual(self.report(uid)["state"], "answered")
        self.assertFalse(self.decisions())

    def test_return_reopen_and_subsequent_round_keep_original_decision(self):
        uid, = self.answered()
        first = self.report(uid)["rounds"][0]
        self.decision(uid, 1)
        self.expect("inbox_sync", "closed")
        original = self.out / f"{uid}.1.decision.json"
        saved = original.read_bytes()
        self.expect("review_preview", "revisionChanged", id=uid, action="return", comment="修改第一轮")
        self.expect("review_preview", "invalidArguments", id=uid, action="reopen")
        expected = self.preview(id=uid, action="reopen", comment="还需说明运费")
        self.expect("review_decide", "reopened", expected=expected, from_command=True)
        self.expect("review_decide", "revisionChanged", expected=expected, from_command=True)
        self.panel.assert_not_called()
        second = self.expect("inbox_next", "next")
        item, = second["items"]
        self.assertEqual((item["revision"], item["request"]), (2, "还需说明运费"))
        self.assertEqual(item["rounds"], [first])
        self.expect("inbox_resolve", "closed", **{"id": uid, "revision": 2, "send_id": second["send_id"],
                                                  "as": "answered", "note": "补充说明"})
        self.expect("inbox_sync", "closed")
        self.assertEqual(self.report(uid)["state"], "answered")
        self.expect("review_preview", "revisionChanged", id=uid, number=1)
        next_preview = self.preview(id=uid, number=2, action="return", comment="说明门槛")
        self.panel.return_value = "confirmed"
        self.expect("review_decide", "decided", expected=next_preview, from_command=True)
        self.assertEqual(self.report(uid)["pending"], "说明门槛")
        self.assertEqual(original.read_bytes(), saved)
        self.assertEqual(self.report(uid)["rounds"][0], first)
        self.assertEqual([v["expected"]["action"] for v in self.decisions()], ["reopen", "return"])

    def test_history_descending_limit_scheme_and_detail_do_not_claim(self):
        older, newer = self.answered(2)
        draft = self.write_ticket("ask", sent=False, created=30)
        self.expect("inbox_sync", "closed")
        prior = (self.device.root / "queue.json").read_bytes()
        recent = self.expect("history", "history", limit=2)["items"]
        self.assertEqual([r["id"] for r in recent], [draft, newer])
        only, = self.expect("history", "history", id=older)["items"]
        self.assertEqual(only["rounds"][0]["reply"], "答复 1")
        self.assertFalse(self.expect("history", "history", archived=True)["items"])
        project = self.project / "Cart.xcodeproj"
        project.mkdir()
        self.panel.return_value = json.dumps({"project": {"schemes": ["Cart", "UITests"]}})
        self.assertEqual(self.expect("history", "schemes", show="schemes")["schemes"], ["Cart", "UITests"])
        self.panel.assert_called_once_with(["xcodebuild", "-list", "-json", "-project", project,
                                            "-skipPackageUpdates", "-disableAutomaticPackageResolution"], timeout=120)
        self.assertEqual((self.device.root / "queue.json").read_bytes(), prior)

    def test_workspace_scheme_discovery_is_read_only_and_container_specific(self):
        # 与项目并排的工作区可能只有一部分 Scheme 相同，不能把 project 键下的列表当作 workspace。
        workspace = self.project / "多应用.xcworkspace"
        workspace.mkdir()
        (self.project / "Cart.xcodeproj").mkdir()
        config = dict(self.config, container=str(workspace), target="Cart", sourceRoot=str(self.project))
        common.save(common.CONFIG, config)
        before = common.CONFIG.read_bytes()
        self.panel.return_value = json.dumps({"workspace": {"schemes": ["主应用", "测试副本"]}})
        self.assertEqual(self.expect("history", "schemes", show="schemes")["schemes"], ["主应用", "测试副本"])
        self.panel.assert_called_once_with(["xcodebuild", "-list", "-json", "-workspace", workspace,
                                            "-skipPackageUpdates", "-disableAutomaticPackageResolution"], timeout=120)
        for malformed in ("not-json", '{"project":{"schemes":[]}}', '{"workspace":{"schemes":"invalid"}}'):
            with self.subTest(output=malformed), self.assertRaises(common.Problem):
                self.panel.return_value = malformed
                self.call("history", show="schemes")
        self.assertEqual(common.CONFIG.read_bytes(), before)
        self.assertFalse((common.storage(config) / "queue.json").exists())

    def test_conversations_release_and_auto_notification_never_send_user_content(self):
        self.expect("conversations", "commandRequired", action="bind", auto_wake=True)
        self.expect("conversations", "invalidArguments", "anonymous", action="bind", auto_wake=True,
                    from_command=True)
        self.expect("conversations", "empty", action="bind", from_command=True)
        self.expect("conversations", "assignedElsewhere", self.other, action="release", from_command=True)
        self.assertFalse(self.call("conversations")["autoWake"])
        self.expect("conversations", "released", action="release", from_command=True)
        self.expect("conversations", "empty", self.other, action="bind", auto_wake=True, from_command=True)
        self.write_ticket("ask", sent=False, note="此条还未发送")
        self.expect("inbox_sync", "empty", self.other)
        self.notify.assert_not_called()
        uid = self.write_ticket("ask", note='隐私文本 "$looplab install"', context="来自页面", screen="个人页")
        batch = self.expect("inbox_sync", "queued", self.other)
        sid = batch["send_id"]
        self.assertTrue(common.valid_id(sid))
        self.assertEqual(batch["notice"], "queued")
        self.assertFalse(batch["owned"])
        self.expect("inbox_sync", "queued", self.other)
        self.notify.assert_called_once()
        self.assertEqual(self.notify.call_args.args[0],
                         ["codex", "queue", "--thread", self.other, "--resume", "--message", "$looplab " + sid])
        self.assertEqual(self.notify.call_args.kwargs["stdin"], sends.subprocess.DEVNULL)
        self.assertEqual(self.report(uid)["state"], "sent")
        self.expect("conversations", "busy", self.other, action="release", from_command=True)
        self.expect("inbox_next", "next", self.other, send_id=sid)
        self.assertEqual(self.report(uid)["state"], "working")

    def test_auto_notification_unconfirmed_does_not_repeat_or_steal_ownership(self):
        self.notify.side_effect = OSError("终端暂不可用")
        self.expect("conversations", "empty", action="bind", auto_wake=True, from_command=True)
        self.write_ticket("ask")
        batch = self.expect("inbox_sync", "queued")
        self.assertEqual(batch["notice"], "unconfirmed")
        self.assertFalse(batch["owned"])
        self.expect("inbox_sync", "queued")
        self.notify.assert_called_once()
        self.expect("inbox_next", "next", send_id=batch["send_id"])

    def test_project_change_while_waiting_never_pulls_the_new_destination(self):
        uid, = self.answered()
        selection = self.preview(id=uid)
        # 弹框后切换设备，原确认不得连带同步新目的地，即使其余项目参数相同。
        def change_device(*_args, **_kwargs):
            with common.exclusive():
                common.save(common.CONFIG, dict(self.config, device="SIM-SECOND"))
            return "confirmed"

        self.panel.side_effect = change_device
        self.command.reset_mock()
        self.expect("review_decide", "revisionChanged", expected=selection, from_command=True)
        self.command.assert_not_called()
        self.assertEqual(self.report(uid)["state"], "answered")

    def test_standalone_expected_must_retain_original_comment(self):
        uid, = self.answered()
        preview = self.preview(id=uid, action="return", comment="增加一个例子")
        # 正常客户端只回传 expected。因此不能靠另一处重复传入的 comment 检查内容是否变过。
        altered = dict(preview, comment="替换成完全不同的要求")
        self.expect("review_decide", "revisionChanged", expected=altered, from_command=True)
        self.panel.assert_not_called()
        self.assertEqual(self.report(uid)["state"], "answered")

    def test_archive_restore_preserves_round_images_and_does_not_claim_archived_drafts(self):
        uid, = self.answered()
        draft = self.write_ticket("ask", sent=False)
        self.expect("inbox_sync", "closed")
        original = self.report(uid)
        self.expect("archive", "commandRequired", action="archive", id=uid)
        self.expect("archive", "archived", action="archive", ids=[uid, draft], from_command=True)
        self.assertFalse(self.expect("inbox_pending", "empty")["items"])
        archived = self.expect("history", "history", archived=True)
        self.assertEqual({row["id"] for row in archived["items"]}, {uid, draft})
        self.expect("review_preview", "revisionChanged", id=uid)
        self.expect("send_control", "revisionChanged", id=draft, action="send", from_command=True)
        self.expect("archive", "restored", action="restore", ids=[uid, draft], from_command=True)
        data, images = inbox.dispatch("quare_inbox_show", {"id": uid, "include_screenshot": True}, self.owner)
        self.assertEqual(data["state"], "shown")
        self.assertEqual(len(images), 3)
        self.assertTrue(all(path.is_file() for path in images))
        self.assertEqual(self.report(uid), original)
        self.assertEqual(self.report(draft)["state"], "draft")

    def test_send_only_selected_drafts_and_never_grow_an_owned_batch(self):
        first, later = (self.write_ticket("ask", sent=False) for _ in range(2))
        self.expect("inbox_sync", "empty")
        self.expect("send_control", "commandRequired", action="send", id=first)
        queued = self.expect("send_control", "queued", action="send", id=first, from_command=True)
        self.assertEqual(self.report(later)["state"], "draft")
        sid = queued["send_id"]
        self.expect("inbox_next", "next", send_id=sid)
        self.expect("archive", "busy", action="archive", ids=[first, later], from_command=True)
        self.assertFalse(self.expect("history", "history", archived=True)["items"])
        self.expect("send_control", "pending", action="send", id=later, from_command=True)
        retained = self.expect("inbox_next", "next", send_id=sid)
        self.assertEqual([row["id"] for row in retained["items"]], [first])
        self.expect("inbox_resolve", "closed",
                    **{"id": first, "send_id": sid, "as": "answered", "note": "本批答复"})
        next_batch = self.expect("inbox_next", "next")
        self.assertNotEqual(sid, next_batch["send_id"])
        self.assertEqual([row["id"] for row in next_batch["items"]], [later])

    def test_device_sends_archived_draft_before_mac_restores(self):
        uid = self.write_ticket("ask", sent=False)
        self.expect("inbox_sync", "empty")
        self.expect("archive", "archived", id=uid, action="archive", from_command=True)
        # 移动端可能离线，收到 Mac 的归档意图前先在自己的 out 目录完成了发送。
        # 保留发送事实，但恢复之前不能进入自动唤醒、普通待办或可领取的队列。
        ticket = self.out / f"{uid}.json"
        common.save(ticket, dict(common.read(ticket), sent=True))
        self.expect("inbox_sync", "empty")
        self.assertEqual(self.report(uid)["state"], "sent")
        self.expect("inbox_next", "empty")
        self.assertEqual(self.expect("inbox_pending", "empty")["items"], [])
        self.notify.assert_not_called()
        self.expect("archive", "restored", id=uid, action="restore", from_command=True)
        pending = self.expect("inbox_pending", "pending")["items"]
        self.assertEqual([(r["id"], r["state"]) for r in pending], [(uid, "sent")])
        claimed = self.expect("inbox_next", "next")
        self.assertEqual([row["id"] for row in claimed["items"]], [uid])

    def test_stop_prevents_auto_reclaim_retry_keeps_saved_reply(self):
        self.expect("conversations", "empty", action="bind", auto_wake=True, from_command=True)
        first, last = self.write_ticket("ask"), self.write_ticket("ask")
        sid = self.expect("inbox_sync", "queued")["send_id"]
        self.expect("inbox_next", "next", send_id=sid)
        self.expect("inbox_resolve", "working",
                    **{"id": first, "send_id": sid, "as": "answered", "note": "已答"})
        self.expect("send_control", "stopped", action="stop", send_id=sid, from_command=True)
        # 同步和普通领取都不能撤销 stop。只有明确 retry 才恢复，上一条答复保持原样。
        self.call("inbox_sync")
        self.notify.assert_called_once()
        self.assertNotEqual(self.call("inbox_next")["state"], "next")
        self.expect("inbox_progress", "stopped", id=last, send_id=sid, step="旧动作")
        self.expect("send_control", "queued", action="retry", send_id=sid, from_command=True)
        resumed = self.expect("inbox_next", "next", send_id=sid)
        self.assertEqual([row["id"] for row in resumed["items"]], [last])
        self.expect("inbox_resolve", "closed",
                    **{"id": last, "send_id": sid, "as": "answered", "note": "恢复后完成"})
        self.assertEqual(len(self.report(first)["rounds"]), 1)

    def test_transfer_and_release_preserve_send_and_block_late_reply(self):
        uid = self.write_ticket("ask")
        self.expect("inbox_sync", "pending")
        sid = self.expect("inbox_next", "next", from_command=True)["send_id"]
        self.expect("send_control", "invalidArguments", action="transfer", send_id=sid,
                    to_session=self.owner, from_command=True)
        self.expect("send_control", "queued", action="transfer", send_id=sid,
                    to_session=self.other, from_command=True)
        self.expect("inbox_next", "handedOver", send_id=sid)
        self.expect("inbox_progress", "handedOver", id=uid, send_id=sid, step="原会话迟到")
        self.expect("inbox_next", "next", self.other, send_id=sid)
        self.expect("send_control", "queued", self.other, action="release", send_id=sid, from_command=True)
        self.assertFalse(self.call("conversations")["bound"])
        third = common.identifier()
        self.expect("inbox_next", "next", third, send_id=sid, from_command=True)
        reply = {"id": uid, "send_id": sid, "as": "answered", "note": "由新会话完成"}
        late = self.call("inbox_resolve", self.other, **reply)
        self.assertIn(late["state"], ("otherSession", "handedOver"))
        self.expect("inbox_resolve", "closed", third, **reply)
        self.assertEqual(len(self.report(uid)["rounds"]), 1)
        self.notify.assert_not_called()

    def fake_compiler(self):
        import target
        self.override(target, "settings", return_value={
            "PRODUCT_BUNDLE_IDENTIFIER": self.device.bundle, "FULL_PRODUCT_NAME": "Cart.app"})
        self.compiler = self.override(target, "compile_overlay", return_value=self.root / "Cart.app")
        # 仅模拟设备收到一次新安装时的启动回执。实际比对仍由 Target 完成。
        def launched(_app):
            self.build = common.read(self.device.root / "attempt.json")["id"]
            (self.out / "ready.txt").write_text(self.build)
        self.launch = self.override(target.Target, "launch", side_effect=launched)

    def failed_fix(self):
        self.fake_compiler()
        uid = self.write_ticket()
        self.expect("inbox_sync", "pending")
        sid = self.expect("inbox_next", "next", from_command=True)["send_id"]
        self.expect("install", "busy", action="start", send_id=sid, from_command=True)
        self.source.write_text("let changed = 2\n")
        self.compiler.side_effect = common.Problem("模拟首次构建失败")
        self.expect("inbox_resolve", "buildFailed",
                    **{"id": uid, "send_id": sid, "as": "fixed", "note": "已按要求修复"})
        return uid, sid

    def test_waiving_install_never_supplies_a_fake_boot_receipt(self):
        uid, sid = self.failed_fix()
        self.expect("install", "commandRequired", action="waive", send_id=sid)
        self.expect("install", "boundToOtherSession", self.other, action="waive", send_id=sid, from_command=True)
        result = self.expect("install", "closed", action="waive", send_id=sid, from_command=True)
        self.assertEqual(result["install"], "waived")
        self.assertFalse(result["installID"])
        item, = self.report(uid)["rounds"]
        self.assertEqual((item["result"], item["installID"]), ("waived", ""))
        self.expect("install", "noOpenSend", action="waive", send_id=sid, from_command=True)
        self.compiler.assert_called_once()
        self.launch.assert_not_called()

    def test_explicit_install_and_failed_send_retry_require_fresh_boot(self):
        uid, sid = self.failed_fix()
        initial = self.build
        self.compiler.side_effect = None
        result = self.expect("send_control", "closed", action="retry", send_id=sid, from_command=True)
        self.assertEqual(result["install"], "installed")
        self.assertEqual(result["installID"], self.build)
        self.assertNotEqual(self.build, initial)
        self.assertEqual(len(self.report(uid)["rounds"]), 1)
        self.assertEqual(self.report(uid)["state"], "waiting")
        self.assertEqual(self.compiler.call_count, 2)
        self.launch.assert_called_once()

    def test_manual_install_is_explicit_and_not_replayed_by_status(self):
        self.fake_compiler()
        self.expect("install", "commandRequired", action="start")
        before = self.build
        self.expect("install", "noOpenSend", action="start", send_id=common.identifier(), from_command=True)
        receipt = self.expect("install", "installed", action="start", from_command=True)
        self.assertNotEqual(self.build, before)
        self.assertEqual(self.build, receipt["installID"])
        self.assertEqual(self.call("status")["installation"], self.build)
        self.launch.assert_called_once()
