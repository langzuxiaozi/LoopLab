"""整批提交、原生领取和验收证据回归。只运行在 Sandbox 的临时工程与模拟文件系统。"""
import os
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from .test_pipeline import PNG, Sandbox
else:
    from test_pipeline import PNG, Sandbox

import agent
import common
import inbox
import native_agent
import native_audit
import pages
import target
import workflow


class PhoneBatchTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.boot()
        self.thread = common.identifier()
        common.save(common.CONFIG, self.config)
        common.save(self.device.root / "native-thread.json", {"thread": self.thread})
        with common.exclusive():
            native_agent.attach(self.device, self.thread, None)
        # 所有照片、启动回执、原生工具事件与验收决定只在本用例独立目录内建立。
        # 模拟器命令、编译器、模型调用均不允许真实执行。
        self.override(target, "settings", return_value={
            "PRODUCT_BUNDLE_IDENTIFIER": self.device.bundle, "FULL_PRODUCT_NAME": "Cart.app"})
        self.compiler = self.override(target, "compile_overlay", return_value=self.root / "Cart.app")
        self.install = self.override(target.Target, "launch", side_effect=self._installed)
        self.open_page = self.override(target.Target, "_open")
        self.override(pages, "resume_argument", side_effect=lambda c, value: "route=" + value if value else "")
        self.override(target.instrument, "resume_argument", side_effect=pages.resume_argument)

    def _installed(self, _app, _route=""):
        self.build = common.read(self.device.root / "attempt.json")["id"]
        (self.out / "ready.txt").write_text(self.build)

    def submit(self, ids):
        key = common.identifier()
        common.save(self.out / (key + ".send.json"), dict(id=key, ids=ids))
        return key

    def tick(self):
        return native_agent.tick(self.device, self.thread)

    def test_incomplete_group_never_delivers_whichever_ticket_arrived_first(self):
        first = self.write_ticket(sent=False, created=1)
        self.assertIsNone(self.tick())
        second = self.write_ticket(sent=False, created=2)
        image = self.out / (second + ".crop.png")
        image.write_bytes(PNG[:-3])
        key = self.submit([second, first])
        self.assertIsNone(self.tick())
        self.assertEqual(self.report(first)["state"], "draft")
        image.write_bytes(PNG)
        send, _ = self.tick()
        self.assertIsNone(self.tick())
        q = workflow.Queue(self.device)
        self.assertEqual(list(q.mcp["batches"][send]["revisions"]), [first, second])
        for uid in [first, second]:
            self.assertEqual(q.rows[uid]["submission"], key)
            self.assertTrue(q.rows[uid]["ticket"]["sent"])
            self.assertFalse(common.read(self.out / (uid + ".json"))["sent"])
        self.compiler.assert_not_called()

    def test_foreign_missing_duplicate_or_oversized_manifest_is_not_a_submission(self):
        ids = [self.write_ticket(sent=False) for _ in range(9)]
        for values in [[], ids, [ids[0], ids[0]], [ids[1], "../other"], [ids[2], {}],
                       [ids[3], common.identifier()], [ids[4], self.write_ticket(sent=False, installID=common.identifier())]]:
            self.submit(values)
        common.save(self.out / (common.identifier() + ".send.json"), {"id": common.identifier(), "ids": [ids[5]]})
        self.assertIsNone(self.tick())
        self.assertTrue(all(self.report(uid)["state"] == "draft" for uid in ids))

    def test_send_now_only_wakes_current_ticket_and_leaves_prior_drafts(self):
        # 即使多页的旧草稿已经同步到 Mac，立即发送也只允许新清单内的单条唤醒原线程。
        drafts = [self.write_ticket(sent=False, created=n+1) for n in range(2)]
        self.assertIsNone(self.tick())
        single = self.write_ticket("ask", sent=False, created=3)
        key = self.submit([single])
        send, _ = self.tick()
        q = workflow.Queue(self.device)
        self.assertEqual(q.mcp["batches"][send]["revisions"], {single: 1})
        self.assertEqual(q.rows[single]["submission"], key)
        self.assertTrue(all(q.rows[uid]["report"]["state"] == "draft" for uid in drafts))
        self.assertIsNone(self.tick())

    def test_separate_submissions_are_not_merged_even_when_seen_in_one_poll(self):
        ids = [self.write_ticket(sent=False, created=n) for n in range(4)]
        self.submit(ids[2:])
        self.submit(ids[:2])
        send, _ = self.tick()
        q = workflow.Queue(self.device)
        self.assertEqual(list(q.mcp["batches"][send]["revisions"]), ids[:2])
        self.assertTrue(all(q.rows[uid]["report"]["state"] == "sent" for uid in ids[2:]))

    def test_unbound_queue_uses_same_submission_boundary(self):
        # 未绑定模式只能读取本次的两个问题，另一份清单要到第二次处理时才能进入模型。
        q = workflow.Queue(self.device)
        q.mcp.update(bound="", autoWake=False, native=False)
        ids = [self.write_ticket("ask", sent=False, created=n) for n in range(3)]
        self.submit(ids[:2])
        self.submit(ids[2:])
        with patch.object(agent, "resolve", side_effect=self.reply) as model:
            q.run()
            self.assertEqual([row["ticket"]["id"] for row in model.call_args.args[1]], ids[:2])
            self.assertEqual(self.report(ids[2])["state"], "sent")
            q.run()
            self.assertEqual([row["ticket"]["id"] for row in model.call_args.args[1]], ids[2:])
        self.compiler.assert_not_called()

    def _resolve(self, task, expected, names=None, observations=None):
        # 调用真实 MCP 业务路由。仅以进程内的测试替身发出工具完成事件，核实每个条目的独立状态。
        send, attempt = task
        turn = common.identifier()

        def complete(_, on_event, should_stop=None):
            def call(name, **args):
                op = "quare_inbox_" + name
                with patch.dict(os.environ, {"LOOPLAB_NATIVE_SCOPE": self.device.root.name}):
                    data, _ = inbox.dispatch(op, dict(send_id=send, **args), self.thread)
                self.assertNotIn("code", data)
                on_event(("mcp", op, "completed", turn))
                return data
            items = call("next")["items"]
            self.assertEqual([item["id"] for item in items], expected)
            before = self.compiler.call_count
            for pos, item in enumerate(items):
                uid = item["id"]
                report = self.report(uid)
                self.assertEqual(report["sendID"], send)
                self.assertEqual(report["sourceLocations"], item["sourceLocations"])
                file = names[uid] if names else "App.swift"
                if observations is not None:
                    self.assertEqual(item.get("observations"), observations[uid])
                args = dict(id=uid, revision=item["revision"], files=[file])
                call("progress", step="检查当前页面", **args)
                source = self.project / file
                source.write_text(source.read_text() + "// " + uid + "\n")
                call("resolve", **args, **{"as": "fixed", "request_id": common.identifier(), "note": "已修改"})
                # 第一个答复后没有单独构建，最后一项答复才真实进入 Queue.install。
                self.assertEqual(self.compiler.call_count, before + (pos == len(items) - 1))
            on_event(("end", turn, "completed", ""))

        server = SimpleNamespace(thread=self.thread, begin=lambda *_: turn, complete=complete)
        native_agent.deliver(server, self.device, send, attempt)

    def _capture(self, uid, number):
        ticket = common.read(self.out / (uid + ".json"))
        proof = dict(id=uid, number=number, installID=self.build, launchID=common.identifier())
        if "browse" in ticket:
            proof.update(browse=ticket["browse"], launchBrowse=ticket["browse"])
        else:
            proof.update(viewport=ticket["viewport"], launchViewport=uid)
        common.save(self.out / f"{uid}.{number}.match.json", proof)
        (self.out / f"{uid}.{number}.after.png").write_bytes(PNG)
        return proof

    def test_mixed_two_pages_with_diagnostics_and_separate_second_round(self):
        # 只在本用例的虚拟工程打开能力，不接触真实工作台、设备、模型或验收目录。
        import source_scope
        self.override(source_scope, "enabled", side_effect=lambda c, key: c == self.config)
        (self.project / "Detail.m").write_text('label.text = @"笔记";')
        (self.project / "Detail.h").write_text("// header")
        diagnostic = dict(trail=[dict(kind="tap", secondsAgo=5)], logs=[dict(kind="detail_open", secondsAgo=3)],
                          keyboard=[0, 530, 390, 315], hierarchy=["UIWindow", "UILabel"])
        first = self.write_ticket(sent=False, created=1, browse="library", observations=dict(diagnostic, private="drop"))
        second = self.write_ticket(sent=False, created=2, browse="library.tide", observations=diagnostic)
        self.submit([first, second])
        initial = self.tick()
        names, evidence = {first: "App.swift", second: "Detail.m"}, {first: None, second: diagnostic}
        self._resolve(initial, [first, second], names, evidence)
        self.install.assert_called_once()
        self._capture(first, 1)
        self.assertIsNone(self.tick())
        self._capture(second, 1)
        self.decision(first, 1)
        self.decision(second, 1, action="return", comment="放大笔记")
        self._resolve(self.tick(), [second], names, evidence)
        self._capture(second, 2)
        self.decision(second, 2)
        self.assertIsNone(self.tick())
        audit = native_audit.audit_batch(self.device, initial[0])
        self.assertEqual(audit["installedVersions"], 2)
        self.assertEqual(audit["automaticPages"], 3)
        self.assertEqual(self.source.read_text().count(first), 1)
        self.assertEqual((self.project / "Detail.m").read_text().count(second), 2)
        self.assertEqual([len(item["rounds"]) for item in audit["items"]], [1, 2])

    def test_two_pages_one_install_independent_return_and_audit(self):
        first = self.write_ticket(sent=False, created=1, browse="v1.home")
        second = self.write_ticket(sent=False, created=2, viewport=dict(tab="detail"))
        submission = self.submit([second, first])
        initial = self.tick()
        self._resolve(initial, [first, second])
        self.install.assert_called_once()
        first_build = self.build
        self.assertEqual(self.report(first)["rounds"][0]["installID"], first_build)
        self.assertEqual(self.report(second)["rounds"][0]["installID"], first_build)
        self.open_page.assert_not_called()
        self._capture(first, 1)
        self.assertIsNone(self.tick())
        self.open_page.assert_called_once_with("looplab-viewport=" + second)
        self.assertEqual(self.report(first)["state"], "review")
        self.decision(first, 1, action="return", comment="增加留白")
        self.assertIsNone(self.tick())
        self.assertEqual(self.report(first)["state"], "sent")
        # 第二页未复拍时不允许新安装覆盖它，也不允许反复重启同一页。
        self.install.assert_called_once()
        self.open_page.assert_called_once()
        proof = self._capture(second, 1)
        self.decision(second, 1)
        self._resolve(self.tick(), [first])
        self.assertEqual(self.report(second)["state"], "accepted")
        self.assertEqual(len(self.report(second)["rounds"]), 1)
        self.assertNotEqual(self.build, first_build)
        self.assertEqual(self.install.call_count, 2)
        self._capture(first, 2)
        self.decision(first, 2)
        self.assertIsNone(self.tick())
        self.assertIsNone(self.tick())
        audit = lambda: native_audit.audit_batch(self.device, initial[0])
        result = audit()
        self.assertEqual(result["submission"], submission)
        self.assertEqual(result["initialInstall"], first_build)
        self.assertEqual(result["initialPageCount"], 2)
        self.assertEqual(result["installedVersions"], 2)
        self.assertEqual(result["automaticPages"], 3)
        self.assertTrue(result["allPagesAutomatic"])
        self.assertEqual([[r["decision"] for r in item["rounds"]] for item in result["items"]],
                         [["return", "accept"], ["accept"]])
        # 保留已验收事实，但不能把人工导航、陈旧或伪造的证明算作自动恢复。
        match = self.device.local / f"{second}.1.match.json"
        common.save(match, dict(proof, launchViewport=first))
        self.assertFalse(audit()["allPagesAutomatic"])
        common.save(match, dict(proof, installID=self.build))
        with self.assertRaises(common.Problem):
            audit()
        common.save(match, proof)
        common.save(self.device.local / f"{second}.1.decision.json", dict(id=second, number=True, action="accept"))
        with self.assertRaises(common.Problem):
            audit()
