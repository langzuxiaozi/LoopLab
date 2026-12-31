"""只替换模型、编译、设备启动；读写真实磁盘队列并重建 Queue 模拟进程重启。"""
from types import SimpleNamespace
if __package__:
    from .test_pipeline import Sandbox, PNG
else:
    from test_pipeline import Sandbox, PNG

import agent
import common
import inbox
import target
import workflow
import source_locations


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
