"""工程目录和登录期后台服务。只允许临时工作台，禁止调用真实的系统服务或设备。"""
import json
import os
import plistlib
import time
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from .test_pipeline import Sandbox
else:
    from test_pipeline import Sandbox

import background
import common
import management
import native_agent
import projects
import target
import workflow


class CatalogTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.boot()
        common.save(common.CONFIG, self.config)
        self.other = dict(self.config, device="SIM-B")
        management.remember(self.other)
        self.other_id = common.storage(self.other).name
        self.env = patch.dict(os.environ, {"LOOPLAB_SCOPE": json.dumps(projects.scope(self.config))})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.files = [common.storage(c) / "queue.json" for c in (self.config, self.other)]

    def action(self, op, **kw):
        with common.exclusive():
            return projects.update(SimpleNamespace(op=op, **kw))

    def test_distinct_sources_and_identical_ticket_id(self):
        uid = self.write_ticket(sent=False)
        workflow.Queue(self.device).sync()
        data = common.read(self.files[0])
        data["items"][uid]["ticket"]["note"] = "另一台设备"
        data["mcp"].update(bound=common.identifier())
        common.save(self.files[1], data)
        apps = projects.catalog()["apps"]
        self.assertEqual(len(apps), 2)
        self.assertEqual([app["items"][0]["id"] for app in apps], [uid, uid])
        self.assertNotEqual(apps[0]["items"][0]["note"], apps[1]["items"][0]["note"])
        for key in ("folder", "config", "team", "bound", data["mcp"]["bound"]):
            self.assertNotIn(json.dumps(key), json.dumps(apps))
        self.assertEqual(common.read(self.files[1]), data)

    def test_switch_rechecks_selection_and_preserves_thread(self):
        old = dict(mcp=dict(native=True, bound=common.identifier()))
        common.save(self.files[0], old)
        with patch.object(target, "configure", return_value=self.other):
            self.action("project-select", id=self.other_id)
        self.assertEqual(common.selection(), self.other)
        self.assertEqual(common.read(self.files[0]), old)
        with self.assertRaises(common.Problem):
            self.action("project-rename", id=self.other_id, name="过期窗口")

    def test_no_switch_during_processing_or_stale_configuration(self):
        for data in (dict(mcp=dict(active="batch")), dict(mcp=dict(syncError="未传输")),
                     dict(items={"x": dict(report=dict(state="waiting"))})):
            common.save(self.files[0], data)
            with self.assertRaises(common.Problem):
                self.action("project-select", id=self.other_id)
        common.save(self.files[0], {})
        with native_agent.only_worker(self.device), self.assertRaises(common.Problem):
            self.action("project-select", id=self.other_id)
        with patch.object(target, "configure", return_value=dict(self.other, bundle="other")), self.assertRaises(common.Problem):
            self.action("project-select", id=self.other_id)
        self.assertEqual(common.selection(), self.config)

    def test_register_rename_and_remove_only_registration(self):
        with patch.object(target, "configure", return_value=self.other):
            self.assertEqual(self.action("project-add", scheme="Cart"), self.other_id)
        self.assertEqual(common.selection(), self.config)
        self.action("project-rename", id=self.other_id, name="同一源码")
        self.assertEqual(projects.catalog()["apps"][1]["name"], "同一源码")
        common.save(self.files[1], dict(mcp=dict(bound="active")))
        with self.assertRaises(common.Problem):
            self.action("project-remove", id=self.other_id)
        common.save(self.files[1], dict(synced=123))
        self.action("project-remove", id=self.other_id)
        self.assertEqual(common.read(self.files[1]), {"synced": 123})
        self.assertEqual(len(projects.catalog()["apps"]), 1)

    def test_missing_scope_malformed_rows_and_symlinks_stop(self):
        os.environ.pop("LOOPLAB_SCOPE")
        with self.assertRaises(common.Problem):
            self.action("project-remove", id=self.other_id)
        common.save(self.files[1], {"items": {"bad": []}})
        partial = projects.catalog()
        self.assertTrue(partial["warning"])
        self.assertEqual([app["id"] for app in partial["apps"]], [self.device.root.name])
        self.assertIn("background", partial)
        self.files[0].symlink_to(self.files[1])
        with self.assertRaises(common.Problem):
            projects.catalog()

    def test_background_no_secrets_no_global_launch_job(self):
        with patch.object(background.shutil, "which", side_effect=lambda name: "/local/bin/"+name):
            thread = common.identifier()
            spec = background._spec(self.config, thread)
        self.assertNotIn(thread, str(spec))
        self.assertNotIn(self.config["device"], str(spec))
        self.assertEqual(background._file().parent, self.home)
        self.assertEqual(spec["KeepAlive"], {"SuccessfulExit": False})
        self.assertEqual(list(spec["EnvironmentVariables"]), ["PATH"])
        self.assertEqual(spec["ProgramArguments"][-1], background.binding(self.device.root.name, thread))
        self.assertNotEqual(background.binding(self.other_id, thread), spec["ProgramArguments"][-1])

    def test_listener_needs_current_process_and_lock(self):
        self.override(background, "_supported", return_value=True)
        self.override(background, "_control", return_value="job = {\n pid = 123\n}")
        thread = common.identifier()
        common.save(self.files[0], dict(mcp=dict(bound=thread, native=True, autoWake=True)))
        health = dict(ready=True, at=time.time(), pid=123, thread=thread, message="测试")
        path = self.device.root / "native-status.json"
        common.save(path, health)
        self.assertFalse(background.state(self.config)["ready"])
        with native_agent.only_worker(self.device):
            self.assertTrue(background.state(self.config)["ready"])
            for values in (dict(pid=456), dict(at=time.time()-120), dict(thread="old"), dict(ready=False)):
                common.save(path, dict(health, **values))
                self.assertFalse(background.state(self.config)["ready"])

    def test_listener_stop_start_stale_binding_and_work_in_progress(self):
        self.override(background, "_supported", return_value=True)
        control = self.override(background, "_control", return_value=None)
        self.override(background.shutil, "which", side_effect=lambda name: "/local/bin/"+name)
        self.override(native_agent, "selected", return_value=self.device)
        thread = common.identifier()
        state = dict(mcp=dict(bound=thread, native=True, autoWake=True), items={})
        common.save(self.files[0], state)
        common.save(self.device.root/"native-thread.json", dict(thread=thread, rules=native_agent.revision()))
        with self.assertRaises(native_agent.Stopped):
            native_agent.run(expected_binding=background.binding(self.other_id, thread))
        with self.assertRaises(common.Problem):
            background.change(self.config, "start", common.identifier())
        background.change(self.config, "start", thread)
        spec = plistlib.loads(background._file().read_bytes())
        self.assertEqual(spec["Label"], background.label())
        control.assert_called_with("bootstrap", background.domain(), str(background._file()))
        control.return_value = "pid = 123"
        state["mcp"]["active"] = "busy"
        common.save(self.files[0], state)
        with self.assertRaises(common.Problem):
            background.change(self.config, "stop", thread)
        state["mcp"]["active"] = ""
        common.save(self.files[0], state)
        background.change(self.config, "stop", thread)
        control.assert_called_with("bootout", background.domain()+"/"+background.label())

    def test_manual_sync_while_paused_may_resume_only_undelivered_batch(self):
        self.override(background, "_supported", return_value=True)
        self.override(background, "_control", return_value=None)
        self.override(background.shutil, "which", side_effect=lambda name: "/local/bin/"+name)
        self.override(native_agent, "selected", return_value=self.device)
        thread = common.identifier()
        native_agent.attach(self.device, thread, None)
        common.save(self.device.root/"native-thread.json", dict(thread=thread, rules=native_agent.revision()))
        self.write_ticket("ask", sent=True)
        queue = workflow.Queue(self.device)
        queue.sync()
        sid = queue.mcp["active"]
        self.assertEqual(queue.mcp["batches"][sid]["notice"], "waitingForNative")
        # 用户手动同步只会冻结发送记录。启动服务本身不应调用模型，也不能另建一个批次。
        background.change(self.config, "start", thread)
        self.assertTrue(workflow.snapshot(self.config)["mcp"]["nativeCanResume"])
        self.assertEqual(native_agent.reserve(queue)[0], sid)
        self.assertFalse(workflow.snapshot(self.config)["mcp"]["nativeCanResume"])
        with self.assertRaises(common.Problem):
            background.change(self.config, "start", thread)
        self.assertIsNone(native_agent.reserve(queue))

    def test_legacy_offline_source_can_be_reselected_but_not_abandoned(self):
        # 以前版本的工作台能离开需要补传的设备。不能因此永远禁止切回原设备。
        common.save(self.files[1], dict(mcp=dict(syncError="断线"), items={"x":dict(report=dict(state="sent"))}))
        with patch.object(target, "configure", return_value=self.other):
            self.action("project-select", id=self.other_id)
        os.environ["LOOPLAB_SCOPE"] = json.dumps(projects.scope(self.other))
        with patch.object(target, "configure", return_value=self.config), self.assertRaises(common.Problem):
            self.action("project-select", id=self.device.root.name)

    def test_paused_delivery_is_not_reported_as_ready(self):
        thread = common.identifier()
        meta = dict(bound=thread, autoWake=True, native=True)
        health = dict(thread=thread, at=time.time(), ready=True)
        with native_agent.only_worker(self.device):
            common.save(self.home/"management-settings.json", dict(connected=False))
            ok, note = workflow.worker_health(self.device.root, meta, health)
            self.assertFalse(ok)
            self.assertIn("暂停", note)
            common.save(self.home/"management-settings.json", dict(connected=True))
            health.update(ready=False, message="设备连接中断")
            self.assertEqual(workflow.worker_health(self.device.root, meta, health), (False, "设备连接中断"))
