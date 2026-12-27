"""验证页面调度边界。测试只读写临时文件，禁止访问真实模拟器、手机和专用线程。"""
import hashlib
from unittest.mock import patch

if __package__:
    from .test_pipeline import Sandbox
else:
    from test_pipeline import Sandbox

import common
import pages
import navigation
import sends
import workflow


class PageChecks(Sandbox):
    def setUp(self):
        super().setUp()
        self.boot()
        self.queue = workflow.Queue(self.device)
        self.plan = self.device.root / "visits" / (self.build + ".json")
        self.open = self.override(self.device, "reopen")
        self.override(pages, "resume_argument", side_effect=lambda c, address: address)

    def record(self, order, **fields):
        uid = common.identifier()
        ticket = dict(id=uid, created=order, screen="Host", **fields)
        report = dict(id=uid, state="waiting", rounds=[dict(number=1, installID=self.build)])
        self.queue.rows[uid] = dict(ticket=ticket, report=report)
        return uid

    def start(self):
        # 故意逆序输入，保护用户选择的浏览顺序不受模型回复顺序影响。
        tasks = pages.plan(self.config, list(self.queue.rows.values())[::-1])
        pages.start(self.queue, self.build, tasks)
        return tasks

    def matched(self, uid, **changes):
        row = self.queue.rows[uid]
        row["matched"] = dict(id=uid, number=1, installID=self.build, launchID=common.identifier(),
                              launchBrowse=row["ticket"].get("browse"))
        row["matched"].update(changes)
        row["report"]["state"] = "review"

    def test_navigation_path_requires_exact_full_stack_and_launch(self):
        stack = ["Profile", "Settings", "Demo.About"]
        target = dict(stack=stack, scroll="about.scroll", offset=0, extent=5155)
        self.assertTrue(pages.valid_viewport(target))
        self.assertTrue(pages.valid_viewport(dict(stack=stack)))
        for invalid in ([], ["Root"], ["R", "R"], ["R", "App.Controller()"], ["Root", 1],
                        ["Root", "Bad\nName"], ["A" + str(i) for i in range(9)]):
            self.assertFalse(pages.valid_viewport(dict(stack=invalid)))
        other = dict(target, stack=["Profile", "Other", "Demo.About"])
        self.assertFalse(pages.same_viewport(target, other))
        self.assertTrue(pages.same_viewport(dict(scroll="about.scroll", offset=0, extent=5155), target))
        uid = self.record(1, viewport=target)
        second = self.record(2, viewport=other)
        self.assertEqual([p["ids"] for p in self.start()], [[uid], [second]])
        row = self.queue.rows[uid]
        proof = dict(id=uid, number=1, installID=self.build, viewport=target, restoredLayers=2,
                     launchViewport=uid, launchID=common.identifier())
        for change in (dict(restoredLayers=1), dict(restoredLayers=True), dict(viewport=other),
                       dict(launchViewport=second), dict(launchID="wrong"), dict(manual=True), {}):
            common.save(self.device.local / f"{uid}.1.match.json", dict(proof, **change))
            self.assertEqual(workflow.confirm_frame(self.device, row, row["report"]["rounds"][0]), not change)
        self.assertEqual(row["matched"]["restoredLayers"], 2)

    def test_navigation_configuration_is_scoped_and_not_executable(self):
        c, root = self.device.c, self.device.root
        file = root / "navigation.json"
        self.assertEqual(navigation.routes(c, root), [])
        policy = dict(version=1, scope=root.name, paths=[["Demo.Root", "Settings"]])
        common.save(file, policy)
        self.assertEqual(navigation.routes(c, root), policy["paths"])
        self.assertEqual(navigation.tab_hosts(root), [])
        common.save(file, dict(policy, tabHosts=["IndexedTabs"]))
        self.assertEqual(navigation.tab_hosts(root), ["IndexedTabs"])
        for invalid in (["A", "A"], ["openURL:"], [True], "External", ["App.Controller()"]):
            common.save(file, dict(policy, tabHosts=invalid))
            with self.assertRaises(common.Problem):
                navigation.tab_hosts(root)
        for bad in (dict(paths=[["Root", "openURL:"]]), dict(scope="foreign"),
                    dict(paths=policy["paths"] * 2), dict(payload="arbitrary")):
            common.save(file, dict(policy, **bad))
            with self.assertRaises(common.Problem):
                navigation.routes(c, root)

    def test_visible_stack_alone_does_not_certify_navigation(self):
        position = dict(stack=["Profile", "Settings", "About"])
        uid = self.record(1, viewport=position)
        self.start()
        self.matched(uid, viewport=position, launchViewport=uid)
        pages.advance(self.queue, self.build)
        self.assertIn("未验证完整", common.read(self.plan)["stopped"])
        self.assertNotIn("finished", common.read(self.plan))

    def test_reflow_requires_unique_label_geometry_and_current_install(self):
        old = dict(scroll="about.scroll", offset=0, extent=5136)
        label = dict(role="UILabel", label="公司介绍", identifier="", rect=[0.05, 0.32, 0.9, 133/956])
        scroll = dict(role="UIScrollView", identifier=old["scroll"], label="", rect=[0, 0, 1, 1])
        uid = self.record(1, viewport=old, elements=[label, scroll])
        row = self.queue.rows[uid]
        row["ticket"]["screen"] = "Host • 440×956"
        last = row["report"]["rounds"][0]
        now = dict(old, extent=5155)
        layout = dict(role="UILabel", labelHash=hashlib.sha256("公司介绍".encode()).hexdigest(),
                      rect=[0.05, 0.32, 0.9, 151.67/956])
        proof = dict(id=uid, number=1, installID=self.build, viewport=now, reflow=layout)

        def verify(**changes):
            common.save(self.device.local / f"{uid}.1.match.json", dict(proof, **changes))
            return workflow.confirm_frame(self.device, row, last)

        self.assertFalse(pages.same_viewport(old, now))
        self.assertTrue(verify())
        self.assertEqual(row["matched"]["viewport"], now)
        self.assertTrue(verify(manual=True))
        self.assertTrue(row["matched"]["manual"])
        for bad in (dict(number=2), dict(installID=common.identifier()), dict(manual=1), dict(reflow=None),
                    dict(viewport=dict(now, offset=1)), dict(viewport=dict(now, scroll="other")),
                    dict(viewport=dict(now, anchor="a"*24, anchorY=0)), dict(viewport=dict(now, extent=5100)),
                    dict(reflow=dict(layout, labelHash="a"*64)), dict(reflow=dict(layout, rect=[0, 0, 1, True])),
                    dict(reflow=dict(layout, rect=[0.05, 0.35, 0.9, 151.67/956]))):
            with self.subTest(bad=bad):
                self.assertFalse(verify(**bad))
        row["ticket"]["elements"].append(label.copy())
        self.assertFalse(verify(manual=True))

    def test_confirmed_manual_frame_does_not_trigger_restart(self):
        first = self.record(1, browse="v1.home")
        self.record(2, browse="v1.walk.lotus")
        self.start()
        self.matched(first, manual=True)
        pages.advance(self.queue, self.build)
        self.open.assert_not_called()
        self.assertIn("手动复拍", common.read(self.plan)["stopped"])

    def test_grouped_capture_waits_for_every_member_and_advances_only_once(self):
        first = self.record(1, browse="v1.home")
        second = self.record(2, browse="v1.home")
        last = self.record(3, browse="v1.walk.lotus")
        self.assertEqual([p["ids"] for p in self.start()], [[first, second], [last]])
        self.matched(first)
        pages.advance(self.queue, self.build)
        self.open.assert_not_called()
        self.matched(second, launchID=self.queue.rows[first]["matched"]["launchID"])
        pages.advance(self.queue, self.build)
        # 队列对象重新创建，不能丢失已写入的换页意图。
        common.save(self.queue.file, self.queue.data)
        pages.advance(workflow.Queue(self.device), self.build)
        self.open.assert_called_once_with(self.build, "v1.walk.lotus", None)
        self.matched(last)
        pages.advance(self.queue, self.build)
        self.assertIn("finished", common.read(self.plan))

    def test_unexpected_process_or_expired_visit_stays_manual(self):
        first = self.record(1, browse="a")
        last = self.record(2, browse="b")
        self.start()
        self.matched(first, launchBrowse="different")
        pages.advance(self.queue, self.build)
        self.assertIn("手动", self.queue.rows[last]["report"]["message"])
        self.start()
        self.matched(first)
        with patch.object(pages.time, "time", return_value=common.read(self.plan)["pages"][0]["requestedAt"] + 60):
            pages.advance(self.queue, self.build)
        self.assertIn("超时", common.read(self.plan)["stopped"])
        self.open.assert_not_called()

    def test_open_failure_does_not_trigger_repeated_termination(self):
        first = self.record(1, browse="a")
        self.record(2, browse="b")
        self.start()
        self.matched(first)
        self.open.side_effect = common.Problem("设备暂时不可用")
        pages.advance(self.queue, self.build)
        pages.advance(self.queue, self.build)
        self.open.assert_called_once()
        self.assertTrue(common.read(self.plan)["pages"][1]["error"])

    def test_viewport_only_accepts_reproducible_coordinates(self):
        for invalid in ({}, {"tab": "../archive"}, {"tab": "a", "url": "url"}, {"offset": 0},
                        {"tab": "abc.redact"}, {"tab": "abc1234567"},
                        {"scroll": "table", "offset": True, "extent": 200},
                        {"scroll": "table", "offset": 201, "extent": 200}):
            self.assertFalse(pages.valid_viewport(invalid))
        point = dict(scroll="table", offset=336, extent=506)
        self.assertTrue(pages.valid_viewport(point))
        a = self.record(1, viewport=point)
        b = self.record(2, viewport=dict(point, offset=337))
        self.assertEqual([p["ids"] for p in self.start()], [[a], [b]])
        original = self.queue.rows[a]["ticket"]
        proof = dict(id=a, number=1, installID=self.build, viewport=dict(point, offset=337))
        common.save(self.device.local / (a + ".1.match.json"), proof)
        self.assertFalse(workflow.confirm_frame(self.device, {"ticket": original}, proof))

    def test_anchor_requires_digest_and_signed_position_together(self):
        point = dict(scroll="stops", offset=336, extent=506)
        digest = "a" * 24
        for invalid in (dict(anchor=digest), dict(anchorY=0), dict(anchor="row.lotus", anchorY=0),
                        dict(anchor="f" * 23, anchorY=0), dict(anchor=digest, anchorY=True),
                        dict(anchor=digest, anchorY=-10_000_001), dict(anchor=digest, anchorY="0")):
            self.assertFalse(pages.valid_viewport(dict(point, **invalid)))
        self.assertFalse(pages.valid_viewport(dict(tab="guide", anchor=digest, anchorY=0)))
        anchored = dict(point, anchor=digest, anchorY=-3)
        self.assertTrue(pages.valid_viewport(anchored))
        # 老票据不能利用新版本首次采集的锚点放宽绝对坐标要求。反向也不能丢失已知锚点。
        self.assertTrue(pages.same_viewport(point, anchored))
        self.assertFalse(pages.same_viewport(point, dict(anchored, offset=338)))
        self.assertFalse(pages.same_viewport(anchored, point))

    def test_dynamic_height_groups_and_verifies_by_visible_anchor(self):
        point = dict(tab="guide", scroll="stops", offset=336, extent=506, anchor="a" * 24, anchorY=-3)
        moved = dict(point, offset=416, extent=586)
        first = self.record(1, viewport=point, elements=[dict(identifier="title")])
        second = self.record(2, viewport=moved)
        other = self.record(3, viewport=dict(point, anchor="b" * 24))
        shifted = self.record(4, viewport=dict(point, anchorY=-4))
        self.assertEqual([p["ids"] for p in self.start()], [[first, second], [other], [shifted]])

        row = self.queue.rows[first]
        proof = dict(id=first, number=1, installID=self.build, identifier="title", viewport=moved)
        file = self.device.local / (first + ".1.match.json")
        common.save(file, proof)
        self.assertTrue(workflow.confirm_frame(self.device, row, proof))
        self.assertEqual(row["matched"]["viewport"], moved)

        # 第二轮源码定位复用上次的复拍身份，也必须执行相同校验。只改可见行、页签或相对位置，
        # 即使屏幕像素偏移完全等同，收件与续轮都不能认可这个不同页面的证明。
        row["report"]["rounds"][-1]["result"] = "fixed"
        row["matched"].update(identifier="title", site="f" * 16)
        self.assertIsNotNone(sends._last_match(row))
        for update in (dict(anchor="b" * 24), dict(anchorY=1), dict(tab="other"), dict(scroll="other")):
            bad = dict(point, **update)
            common.save(file, dict(proof, viewport=bad))
            self.assertFalse(workflow.confirm_frame(self.device, row, proof))
            row["matched"]["viewport"] = bad
            self.assertIsNone(sends._last_match(row))

    def test_reopen_never_reinstalls_or_uses_a_stale_build(self):
        ticket = common.identifier()
        # 调用真实 target.reopen，替换的仅是外部系统命令。旧安装号必须在发出命令前拒绝。
        with patch.object(self.device, "_open") as opener:
            with self.assertRaises(common.Problem):
                type(self.device).reopen(self.device, common.identifier(), None, ticket)
            opener.assert_not_called()
            type(self.device).reopen(self.device, self.build, None, ticket)
            opener.assert_called_once_with("looplab-viewport=" + ticket)
        self.assertEqual(common.read(self.device.root / "installed.json")["id"], self.build)
