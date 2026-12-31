"""只替换模型、编译、设备启动；读写真实磁盘队列并重建 Queue 模拟进程重启。"""
from types import SimpleNamespace
if __package__:
    from .test_pipeline import Sandbox, PNG
else:
    from test_pipeline import Sandbox, PNG

import agent
import common
import operation_log
import inbox
import target
import workflow
import source_locations
import recycle
from unittest.mock import patch


class RecoveryTests(Sandbox):
    def setUp(self):
        super().setUp()
        common.save(common.CONFIG, self.config)
        self.boot()
        self.q = workflow.Queue(self.device)
        self.model = self.override(agent, "resolve", side_effect=self.reply)
        self.override(target, "settings", return_value={
            "PRODUCT_BUNDLE_IDENTIFIER": self.device.bundle, "FULL_PRODUCT_NAME": "Cart.app"
        })
        self.compiler = self.override(target, "compile_overlay", return_value=self.root / "Cart.app")
        self.launch = self.override(target.Target, "launch", side_effect=self.ready)

    def ready(self, *_):
        self.build = common.read(self.device.root / "attempt.json")["id"]
        (self.out / "ready.txt").write_text(self.build)

    def test_legacy_repeat_and_new_identity_cannot_block_other_repairs(self):
        e = dict(role="UIKit · 重复实例", identifier="llswift."+"a"*20, site="0"*16,
                 rect=[0, 0, .1, .2], label="")
        old = self.write_ticket(elements=[e])
        duplicate = dict(identifier="product.price", label="价格", role="Price", rect=e["rect"],
                         framework="uikit", identityKind="business", ambiguous=True)
        other = self.write_ticket(elements=[duplicate])
        uid = self.write_ticket()
        self.q.run()
        for key in [other, old]:
            self.assertEqual(self.report(key)["state"], "unverified")
            self.assertFalse(workflow.confirm_frame(self.device, self.q.rows[key], self.report(key)["rounds"][0]))
        self.assertEqual(self.report(uid)["state"], "waiting")
        (self.out / f"{uid}.1.after.png").write_bytes(PNG)
        ask = self.write_ticket("ask")
        workflow.Queue(self.device).run()
        self.assertEqual((self.report(uid)["state"], self.report(ask)["state"]), ("review", "answered"))
        self.compiler.assert_called_once()

    def test_protocol_requires_consistent_complete_fields(self):
        element = dict(label="价格", identifier="product.price", role="价格控件", rect=[0,0,.2,.2],
                       framework="uikit", identityKind="business", ambiguous=True)
        uid = self.write_ticket(elements=[element])
        row = common.read(self.out / (uid+".json"))
        self.assertTrue(workflow.valid_ticket(row, uid))
        found = source_locations.locate(self.root, [row], {self.source.relative_to(self.project):
                                          'Text("价格").accessibilityIdentifier("product.price")'})
        self.assertEqual(found[uid][0]["kind"], "ambiguous")
        for change in (dict(ambiguous=1), dict(framework="future"), dict(identityKind="creation"),
                       dict(identityKind="none"), dict(role="UIKit · 重复实例", ambiguous=False)):
            self.assertFalse(workflow.valid_ticket(dict(row, elements=[dict(element, **change)]), uid))
        for key in ("ambiguous", "identityKind", "framework"):
            incomplete = dict(element)
            del incomplete[key]
            self.assertFalse(workflow.valid_ticket(dict(row, elements=[incomplete]), uid))

    def test_abandon_scoped_to_install_and_round_even_when_offline(self):
        uid = self.write_ticket()
        self.q.run()
        args = dict(op="abandon", id=uid, number=1, installation=self.build)
        self.command.side_effect = common.Problem("已离线")
        for bad in (dict(number=2), dict(number=True), dict(installation=common.identifier())):
            with self.assertRaises(common.Problem):
                self.q.action(SimpleNamespace(**{**args, **bad}))
        self.q.action(SimpleNamespace(**args))
        fresh = workflow.Queue(self.device)
        with self.assertRaises(common.Problem):
            fresh.action(SimpleNamespace(**args))
        self.assertEqual(self.report(uid)["state"], "unverified")
        self.command.side_effect = self.locate_container
        self.decision(uid, 1)
        fresh.sync()
        self.assertEqual(self.report(uid)["state"], "unverified")
        self.assertNotEqual(workflow.snapshot(self.config)["message"], "全部标注已验收")

    def test_phone_decision_does_not_replace_valid_review(self):
        a,b = self.write_ticket(),self.write_ticket()
        self.q.run()
        self.decision(a, 1, action="abandon", installID=common.identifier())
        self.q.sync()
        self.assertEqual(self.report(a)["state"], "waiting")
        (self.out / f"{b}.1.after.png").write_bytes(PNG)
        for key in [a,b]:
            self.decision(key, 1, action="abandon", installID=self.build)
        self.q.sync()
        self.assertEqual((self.report(a)["state"], self.report(b)["state"]), ("unverified", "review"))

    def test_partial_submission_cannot_be_split_by_mac_or_mcp(self):
        first, second = [self.write_ticket("ask", sent=False) for _ in range(2)]
        image = self.out / (second + ".crop.png")
        image.write_bytes(PNG[:-3])
        group = common.identifier()
        common.save(self.out/(group+".send.json"), dict(id=group, ids=[first,second]))
        with self.assertRaisesRegex(common.Problem, "同批附件"):
            self.q.action(SimpleNamespace(op="send", id=first))
        self.assertEqual(self.q.rows[first]["pendingSubmission"], group)
        entry = dict(id=first, source=self.build, state="draft", round=0, version=0)
        with self.assertRaises(common.Problem):
            recycle.submit_mac(self.q, dict(restore=False, entries=[entry]))
        self.assertIn(first, self.q.rows)
        session = common.identifier()
        data, _ = inbox.dispatch("quare_send_control", dict(action="send", id=first, from_command=True), session)
        self.assertEqual(data["state"], "revisionChanged")
        data, _ = inbox.dispatch("quare_inbox_next", dict(start_from_pending=True, from_command=True), session)
        self.assertEqual(data["state"], "unsent")
        image.write_bytes(PNG)
        queue = workflow.Queue(self.device)
        queue.sync()
        for uid in (first,second):
            self.assertEqual(queue.rows[uid]["submission"],group)
            self.assertNotIn("pendingSubmission", queue.rows[uid])
            self.assertEqual(self.report(uid)["state"],"sent")

    def late(self):
        uid = self.write_ticket()
        self.launch.side_effect = None
        with self.assertRaisesRegex(common.Problem, "启动凭证"):
            self.q.run()
        self.assertEqual(self.report(uid)["state"], "failed")
        self.ready()
        return uid

    def test_late_boot_on_sync(self):
        uid = self.late()
        workflow.Queue(self.device).sync()
        self.assertEqual(self.report(uid)["state"], "waiting")
        self.assertEqual(self.report(uid)["rounds"][0]["installID"], self.build)
        events = operation_log.recent(self.device.root)
        self.assertEqual([(e["phase"], e["result"]) for e in events if e["build"] == self.build],
                         [("build", "ok"), ("launch", "ok"), ("receipt", "failed"), ("recover", "ok")])
        self.compiler.assert_called_once()
        self.launch.assert_called_once()
        self.model.assert_called_once()

    def test_late_boot_before_retry_does_not_reinstall(self):
        uid = self.late()
        workflow.Queue(self.device).run(retry=True)
        self.assertEqual(self.report(uid)["state"], "waiting")
        self.compiler.assert_called_once()
        self.launch.assert_called_once()
        self.model.assert_called_once()

    def test_foreign_or_superseded_boot_is_ignored(self):
        uid = self.late()
        queue = workflow.Queue(self.device)
        queue.data["pendingInstall"]["rounds"][uid] += 1
        queue.sync()
        self.assertEqual(self.report(uid)["state"], "failed")
        queue.data["pendingInstall"]["rounds"][uid] -= 1
        self.build = common.identifier()
        self.boot()
        queue.sync()
        self.assertEqual(self.report(uid)["state"], "failed")
        self.assertFalse(self.report(uid)["rounds"][0]["installID"])

    def test_mcp_late_boot_recovers_closed_batch_once(self):
        uid = self.write_ticket()
        owner = common.identifier()
        def request(name, **args):
            return inbox.dispatch("quare_inbox_" + name, args, owner)[0]
        request("sync")
        sid = request("next", from_command=True)["send_id"]
        self.source.write_text("let adjusted = 2\n")
        self.launch.side_effect = None
        args = {"id":uid, "as":"fixed", "note":"已改", "send_id":sid}
        self.assertEqual(request("resolve", **args)["state"], "buildFailed")
        self.ready()
        with patch("sends.finish", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                request("sync")
        self.assertIn("pendingInstall", workflow.Queue(self.device).data)
        self.assertEqual(request("sync")["state"], "closed")
        self.assertEqual(self.report(uid)["state"],"waiting")
        self.assertTrue(request("resolve", **args)["replay"])
        self.assertEqual(self.report(uid)["rounds"][0]["installID"], self.build)
        events = operation_log.recent(self.device.root)
        self.assertEqual([(e["phase"], e["result"]) for e in events if e["build"] == self.build],
                         [("build", "ok"), ("launch", "ok"), ("receipt", "failed"),
                          ("recover", "interrupted"), ("recover", "ok")])
        self.assertTrue(all(e["batch"] == sid for e in events if e["build"] == self.build))
        self.compiler.assert_called_once()
        self.launch.assert_called_once()

    def test_late_boot_after_source_changed_does_not_close_failure(self):
        uid = self.late()
        self.source.write_text("let newVersion = 2\n")
        workflow.Queue(self.device).sync()
        self.assertEqual(self.report(uid)["state"], "failed")

    def test_second_compile_failure_cannot_accept_late_first_build(self):
        uid = self.write_ticket()
        owner = common.identifier()
        def request(name, **args):
            return inbox.dispatch("quare_inbox_" + name, args, owner)[0]
        request("sync")
        sid = request("next", from_command=True)["send_id"]
        self.source.write_text("let version = 1\n")
        self.launch.side_effect = None
        first = request("resolve", **{"id":uid, "as":"fixed", "note":"V1", "send_id":sid})
        self.assertEqual(first["state"], "buildFailed")
        self.ready()
        self.source.write_text("let version = 2\n")
        self.compiler.side_effect = common.Problem("V2 编译失败")
        second = request("next", send_id=sid, build_fixed=first["buildFailureID"])
        self.assertEqual(second["state"], "buildFailed")
        self.assertNotEqual(second["buildFailureID"],first["buildFailureID"])
        self.source.write_text("let version = 1\n")
        self.assertEqual(request("sync")["state"], "buildFailed")
        self.assertEqual(self.report(uid)["state"], "failed")
        self.assertEqual(self.compiler.call_count, 2)

    def test_edit_during_compile_preserves_previous_installation(self):
        uid = self.write_ticket()
        previous = common.read(self.device.root / "attempt.json")
        def concurrent_edit(*_):
            self.source.write_text("let human = 3\n")
            return self.root / "Cart.app"
        self.compiler.side_effect = concurrent_edit
        with self.assertRaisesRegex(common.Problem, "构建期间"):
            self.q.run()
        self.launch.assert_not_called()
        self.assertEqual(self.report(uid)["state"], "failed")
        self.assertEqual(common.read(self.device.root / "attempt.json"), previous)
