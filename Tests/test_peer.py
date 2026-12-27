"""两个内置工作台在同一临时工程内共享写锁。Sandbox 禁止所有外部程序和设备操作。"""
from unittest.mock import patch

if __package__:
    from .test_pipeline import Sandbox
else:
    from test_pipeline import Sandbox

import common
import inbox
import native_agent
import target
import workflow


class PeerTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.override(common, "ROOT", self.root / "checkout")
        self.home = common.ROOT / ".loop"
        self.peer = self.home / "phone"
        for module in (common, workflow, target):
            self.override(module, "HOME", self.home)
        self.override(common, "CONFIG", self.home / "selection.json")
        self.device = target.Target(self.config)
        common.save(common.CONFIG, self.config)

    def select_peer(self, config, **data):
        common.save(self.peer / "selection.json", config)
        path = self.peer / common.storage(config).name
        common.save(path / "queue.json", data)
        return path

    def test_shared_phone_lock_and_independent_custom_home(self):
        with common.exclusive():
            self.assertTrue((self.peer / "owner.lock").exists())
            self.assertFalse((self.home / "owner.lock").exists())
            with patch.object(common, "HOME", self.peer):
                self.assertEqual(common.peer_home(), self.home)
                with self.assertRaises(common.Problem), common.exclusive():
                    self.fail("普通窗口占锁时真机窗口不可重入")
            custom = self.root / "custom"
            with patch.object(common, "HOME", custom), common.exclusive():
                self.assertIsNone(common.peer_home())
                self.assertTrue((custom / "owner.lock").exists())

    def test_same_device_and_bundle_blocked_before_io_even_for_another_project(self):
        other = dict(self.config, project=str(self.root / "Other"))
        root = self.select_peer(other)
        queue = workflow.Queue(self.device)
        with patch.object(common, "HOME", self.peer):
            listener = target.Target(other)
        self.assertEqual(listener.root, root)
        with native_agent.only_worker(listener), common.exclusive():
            for command in (queue.run, queue.sync, lambda: queue.install([])):
                with self.assertRaises(workflow.PeerBusy):
                    command()
            self.command.assert_not_called()
            self.assertFalse(self.device.local.exists())
        # 监听结束后锁文件仍在，但已经不占有目标。
        with common.exclusive():
            workflow.require_peer_idle(self.config)

    def test_shared_source_blocks_claim_and_auto_sync_but_keeps_local_snapshots(self):
        other = dict(self.config, device="SIM-B", sourceRoot=str(self.project / "Sources"))
        self.select_peer(other, mcp=dict(active="batch"))
        queue = workflow.Queue(self.device)
        queue.mcp.update(bound=common.identifier(), autoWake=True)
        with common.exclusive(), self.assertRaises(workflow.PeerBusy):
            queue.sync()
        self.command.assert_not_called()
        self.assertFalse(workflow.snapshot(self.config)["busy"])
        for op, args in (("inbox_next", {}), ("send_control", {"action": "send", "from_command": True})):
            reply, _ = inbox.dispatch("quare_" + op, args, common.identifier())
            self.assertEqual(reply["code"], "siblingBusy")
        self.assertFalse(queue.file.exists())
        # 跨设备纯同步只更新本端临时容器，不领取另一工作台正在修改的源码。
        self.boot()
        with common.exclusive():
            workflow.Queue(self.device).sync()
        self.assertTrue(queue.file.exists())

    def test_both_directions_and_passive_rows(self):
        other = dict(self.config, device="SIM-B")
        nested = dict(self.config, sourceRoot=str(self.project / "Sources"))
        with common.exclusive():
            for state in ("draft", "review", "answered", "accepted", "sent"):
                self.select_peer(other, items={"one": dict(report=dict(state=state))})
                workflow.require_peer_idle(nested)
            self.select_peer(other, items={"one": dict(report=dict(state="waiting"))})
            with self.assertRaises(workflow.PeerBusy):
                workflow.require_peer_idle(nested)
            # 目录仅有相同前缀不构成包含关系。
            workflow.require_peer_idle(dict(self.config, project=str(self.project) + "-copy"))
            common.save(self.device.root / "queue.json", dict(mcp=dict(active="old")))
            with patch.object(common, "HOME", self.peer), self.assertRaises(workflow.PeerBusy):
                workflow.require_peer_idle(other)

    def test_invalid_or_redirected_peer_metadata_never_permits_writes(self):
        # 对端配置损坏时仍可打开本机快照，不将它解释为另一端已经停止。
        root = self.select_peer(self.config, items=[])
        with common.exclusive(), self.assertRaises(workflow.PeerBusy):
            workflow.require_peer_idle(self.config)
        (root / "queue.json").rename(root / "backup.json")
        (root / "queue.json").symlink_to(root / "backup.json")
        with common.exclusive(), self.assertRaises(workflow.PeerBusy):
            workflow.require_peer_idle(self.config)
        self.assertEqual(workflow.snapshot(self.config)["items"], [])
