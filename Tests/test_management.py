"""MCP 管理工具回归测试。临时队列与假设备只存在于本用例，未连接真实 Xcode、Codex 或手机。"""
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import common
import management
import mcp_schema
import target


class ManagementTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="looplab-admin-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "独立 数据"
        self.override(common, "HOME", self.home)
        self.override(common, "CONFIG", self.home / "selection.json")
        self.override(common.subprocess, "Popen", side_effect=AssertionError("不允许调用外部程序"))
        self.devices = self.override(target, "devices", return_value=[
            dict(name="练习模拟器", platform="sim", id="SIM-A"),
            dict(name="练习模拟器", platform="sim", id="SIM-B"),
            dict(name="开发机", platform="device", id="DEVICE-A"),
        ])
        self.build_info = self.override(target, "settings", return_value={
            "PRODUCT_BUNDLE_IDENTIFIER": "dev.looplab.unittest", "TARGET_NAME": "Shop"})
        self.project = self.root / "练习店铺"
        (self.project / "Shop.xcodeproj").mkdir(parents=True)
        # 旧六字段登记仍使用根目录。重新识别时应找到独立 App 目录，
        # 避免把没有提供 PBX 成员信息的模拟设置当成整工程授权。
        (self.project / "Shop.swift").write_text("struct Shop {}\n", encoding="utf-8")
        (self.project / "Shop").mkdir()
        (self.project / "Shop/Home.swift").write_text("struct Home {}\n", encoding="utf-8")
        self.config = dict(project=str(self.project), bundle="dev.looplab.unittest", scheme="Shop",
                           device="SIM-A", platform="sim", team="")
        common.save(common.CONFIG, self.config)
        self.queue = SimpleNamespace(data={"mcp": {"active": "", "bound": "test"}})

    def override(self, obj, key, *a, **kw):
        hook = patch.object(obj, key, *a, **kw)
        self.addCleanup(hook.stop)
        return hook.start()

    def call(self, tool, **args):
        with common.exclusive():
            return management.manage("quare_" + tool, args, "test", self.queue)

    def ask(self, tool, **args):
        return self.call(tool, from_command=True, **args)

    def accept(self, task_id, answer="确认"):
        # 模拟用户在本人交互式终端输入，禁止给 MCP 引入 confirmed 字段直通的后门。
        stream = io.StringIO()
        with patch.object(sys, "stdout", stream), patch.object(stream, "isatty", return_value=True), \
             patch.object(sys.stdin, "isatty", return_value=True), patch("builtins.input", return_value=answer):
            return management.confirm(task_id)

    def confirmation(self, result):
        self.assertEqual(result["status"], "requiresConfirmation")
        request = common.read(self.home / "management-confirm.json")
        self.assertIn(request["id"], result["command"])
        return request["id"]

    def test_legacy_selection_discovery_and_normalized_match(self):
        self.assertEqual(management.matches()[0]["config"], self.config)
        self.assertFalse((self.home / "registry.json").exists())
        self.ask("app_manage", action="rename", name="Café")
        self.assertEqual(management.matches("CAFE")[0]["name"], "Café")
        self.assertEqual(management.matches("练习店铺")[0]["config"], self.config)
        self.assertEqual(management.matches("caf"), [])
        other = dict(self.config, device="SIM-B")
        management.remember(other, "Café")
        self.assertEqual(len(management.matches("Café")), 2)
        self.assertEqual(self.ask("app_manage", action="remove", bundle="cafe")["status"], "chooseApp")
        key = common.storage(other).name
        self.assertEqual(management.matches(key)[0]["config"], other)
        self.assertEqual(len(management.matches()), 1)

    def test_project_add_checks_real_directory_and_preserves_history(self):
        other = self.root / "商店 2"
        (other / "Next.xcodeproj").mkdir(parents=True)
        (other / "Next").mkdir()
        (other / "Next" / "View.swift").write_text("struct View {}\n", encoding="utf-8")
        with patch.dict(self.build_info.return_value, TARGET_NAME="Next"):
            result = self.ask("app_add", path=str(other), name="第二个商店")
        self.assertEqual(result["app"]["scheme"], "Next")
        self.assertEqual(result["app"]["target"], "Next")
        self.assertEqual(result["app"]["sourceRoot"], str(other / "Next"))
        self.assertEqual(common.selection()["project"], str(other))
        self.assertEqual(len(management.apps()), 2)
        self.ask("app_manage", action="select", bundle="练习店铺")
        self.assertEqual(common.selection(), self.config)
        self.ask("app_manage", action="scheme", scheme="Debug")
        self.assertEqual(common.selection()["scheme"], "Debug")
        with self.assertRaises(common.Problem):
            self.ask("app_add", path=str(self.root / "缺少工程"))

    def test_first_workspace_registration_and_device_switch_preserve_app_scope(self):
        # 空白工作台没有旧登记项。真实走容器解析和源码检查，只模拟 Xcode 的查询结果。
        common.CONFIG.unlink()
        self.queue = None
        workspace = self.project / "多个 应用.xcworkspace"
        workspace.mkdir()
        (self.project / "Other.xcworkspace").mkdir()
        root = self.project / "界面"
        root.mkdir()
        (root / "View.swift").write_text("struct View {}")
        options = dict(path=str(workspace), device="SIM-A", scheme="调试", target="客户端", source_root=str(root))
        self.assertIsNone(mcp_schema.argument_problem("quare_app_add", options))
        self.build_info.return_value["TARGET_NAME"] = "客户端"
        result = self.ask("app_add", **options)
        config = dict(self.config, scheme="调试", container=str(workspace), target="客户端", sourceRoot=str(root))
        self.assertEqual(common.selection(), config)
        self.assertEqual(len(management.apps()), 1)
        for key in ("target", "container", "sourceRoot"):
            self.assertEqual(result["app"][key], config[key])
        for label in ("客户端", str(workspace), workspace.name):
            self.assertEqual(management.matches(label)[0]["config"], config)
        request = self.confirmation(self.ask("device_select", device="SIM-B"))
        self.assertEqual(self.accept(request)["status"], "selected")
        self.assertEqual(common.selection(), dict(config, device="SIM-B"))
        self.assertEqual(len(management.matches("客户端")), 2)

    def test_explicit_project_and_scheme_change_resolve_new_scope(self):
        # 同一目录同时存在 Pods 工作区和独立工程，用户明确选择 .xcodeproj 时不能自动改走工作区。
        (self.project / "Shop.xcworkspace").mkdir()
        project = self.project / "Shop.xcodeproj"
        for name in ("主应用", "另一个应用", "备用"):
            directory = self.project / name
            directory.mkdir()
            (directory / "App.swift").write_text("struct App {}")
        self.build_info.return_value["TARGET_NAME"] = "主应用"
        self.ask("app_add", path=str(project), target="主应用", source_root=str(self.project / "主应用"))
        self.assertEqual(common.selection()["container"], str(project))
        # 省略 target 和 source_root 必须重新解析，不能把旧 App 的源码目录交给新 App。
        self.build_info.return_value["TARGET_NAME"] = "另一个应用"
        self.ask("app_manage", action="scheme", scheme="调试副本")
        self.assertEqual(common.selection()["target"], "另一个应用")
        self.assertEqual(common.selection()["sourceRoot"], str(self.project / "另一个应用"))
        options = dict(action="scheme", scheme="备用方案", target="另一个应用", source_root=str(self.project / "备用"))
        self.assertIsNone(mcp_schema.argument_problem("quare_app_manage", options))
        self.ask("app_manage", **options)
        self.assertEqual(common.selection()["sourceRoot"], str(self.project / "备用"))
        self.assertEqual(common.selection()["container"], str(project))

    def test_reselect_legacy_entry_keeps_its_queue_and_rechecks_bundle(self):
        # 新检查器会推导出额外字段，历史队列仍须按当初登记的六个字段寻址。
        key = common.storage(self.config).name
        self.ask("app_manage", action="scheme", scheme="新版")
        selected = common.selection()
        self.assertEqual(selected["sourceRoot"], str(self.project / "Shop"))
        self.build_info.return_value.update(TARGET_NAME="Shop", PRODUCT_BUNDLE_IDENTIFIER="dev.changed")
        with self.assertRaises(common.Problem):
            self.ask("app_manage", action="select", bundle=key)
        self.assertEqual(common.selection(), selected)
        self.build_info.return_value["PRODUCT_BUNDLE_IDENTIFIER"] = self.config["bundle"]
        self.ask("app_manage", action="select", bundle=key)
        self.assertEqual(common.selection(), self.config)
        self.assertEqual(management.matches()[0]["id"], key)

    def test_invalid_scope_is_rejected_without_overwriting_selection(self):
        for changes in (dict(container="Shop.xcodeproj"), dict(sourceRoot=str(self.root / "其他项目")),
                        dict(container=str(self.project / "file.swift")), dict(target=" "),
                        dict(sourceRoot=str(self.project / ".." / "其他项目"))):
            with self.subTest(changes=changes), self.assertRaises(common.Problem):
                management.remember(dict(self.config, **changes))
        with self.assertRaises(common.Problem):
            self.ask("app_add", path=str(self.project), source_root="相对目录")
        with self.assertRaises(common.Problem):
            self.ask("app_manage", action="select", target="另一个应用")
        self.assertIsNotNone(mcp_schema.argument_problem("quare_device_select", dict(device="SIM-A", target="App")))
        self.assertIsNotNone(mcp_schema.argument_problem("quare_app_add", dict(path=str(self.project), target=1)))
        self.assertEqual(common.selection(), self.config)
        self.assertFalse((self.home / "registry.json").exists())

    def test_device_selection_requires_exact_usable_id_and_team(self):
        self.assertEqual(len(self.call("devices")["devices"]), 3)
        self.assertEqual(self.ask("device_select", device="练习模拟器")["status"], "chooseDevice")
        self.assertEqual(self.ask("device_select", device="SIM-A", platform="device")["status"], "chooseDevice")
        with self.assertRaises(common.Problem):
            self.ask("device_select", device="DEVICE-A")
        # 未提供团队时，必须先读取所选 App 的有效值再决定是否缺少候选。
        self.assertEqual(self.build_info.call_count, 1)
        self.build_info.reset_mock()
        request = self.confirmation(self.ask("device_select", device="DEVICE-A", team="PERSONAL00"))
        self.assertEqual(self.build_info.call_count, 0)
        self.assertEqual(self.accept(request)["status"], "selected")
        self.assertEqual(common.selection()["team"], "PERSONAL00")
        self.assertEqual(common.selection()["device"], "DEVICE-A")

    def test_resolved_device_team_is_rechecked_at_confirmation(self):
        # 切换设备时的确认记录必须绑定实际团队。配置发生变化不允许错用旧授权。
        self.build_info.return_value.update(DEVELOPMENT_TEAM="TARGET0001")
        request = self.confirmation(self.ask("device_select", device="DEVICE-A"))
        self.build_info.return_value.update(DEVELOPMENT_TEAM="TARGET0002")
        with self.assertRaisesRegex(common.Problem, "变化"):
            self.accept(request)
        self.assertEqual(common.selection(), self.config)
        request = self.confirmation(self.ask("device_select", device="DEVICE-A"))
        self.assertEqual(self.accept(request)["status"], "selected")
        self.assertEqual(common.selection()["team"], "TARGET0002")

    def test_new_project_never_borrows_active_phone_team(self):
        # 同一部手机只表示设备相同，不代表工程签名团队相同。
        current = dict(self.config, platform="device", device="DEVICE-A", team="PERSONAL00")
        common.save(common.CONFIG, current)
        with self.assertRaisesRegex(common.Problem, "开发团队"):
            self.ask("app_add", path=str(self.project), scheme="NewScheme")
        self.assertEqual(common.selection(), current)

    def test_device_selection_blocks_sdk_specific_bundle_change_before_writing(self):
        # 同一 Scheme/Target 可能在 iphoneos 使用另一标识。即使明确确认了换设备也不能换应用。
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                if not legacy:
                    self.ask("app_add", path=str(self.project))
                previous = common.selection()
                registry = common.read(self.home / "registry.json")
                request = self.confirmation(self.ask("device_select", device="DEVICE-A", team="PERSONAL00"))
                with patch.dict(self.build_info.return_value, PRODUCT_BUNDLE_IDENTIFIER="dev.tests.changed"):
                    with self.assertRaisesRegex(common.Problem, "Bundle ID"):
                        self.accept(request)
                self.assertEqual(common.selection(), previous)
                self.assertEqual(common.read(self.home / "registry.json"), registry)

    def test_mcp_cannot_confirm_and_expired_orders_do_nothing(self):
        request = self.confirmation(self.ask("device_select", device="SIM-B", confirmed=True))
        with patch.object(sys.stdin, "isatty", return_value=False), self.assertRaises(common.Problem):
            management.confirm(request)
        with patch.object(management.time, "time", return_value=10**11), self.assertRaises(common.Problem):
            self.accept(request)
        self.assertEqual(common.selection(), self.config)
        self.assertEqual(self.accept(request, answer="取消")["status"], "cancelled")
        with self.assertRaises(common.Problem):
            self.accept(request)

    def test_confirmation_rechecks_selection_and_busy_state(self):
        request = self.confirmation(self.ask("app_manage", action="remove"))
        management.remember(self.config, "改过名称")
        with self.assertRaises(common.Problem):
            self.accept(request)
        request = self.confirmation(self.ask("device_select", device="SIM-B"))
        path = common.storage(self.config) / "queue.json"
        common.save(path, {"mcp": {"active": "new-send"}})
        with self.assertRaises(common.Problem):
            self.accept(request)
        self.assertEqual(common.selection(), self.config)
        self.assertEqual(self.build_info.call_count, 0)

    def test_remove_only_deregisters_and_keeps_queue(self):
        path = common.storage(self.config) / "queue.json"
        common.save(path, {"mcp": {"active": ""}})
        request = self.confirmation(self.ask("app_manage", action="remove"))
        self.assertEqual(self.accept(request)["status"], "removed")
        self.assertEqual(management.apps(), [])
        self.assertFalse(common.selection()["device"])
        self.assertTrue(path.is_file())
        self.assertTrue(self.project.is_dir())

    def test_all_mutations_need_explicit_command(self):
        for tool, args in [
                ("device_select", {"device": "SIM-B"}), ("app_add", {"path": str(self.project)}),
                ("app_manage", {"action": "remove"}), ("agent", {"action": "disconnect"}),
                ("settings", {"background_sync": True}), ("storage", {"action": "clean"})]:
            with self.subTest(tool=tool), self.assertRaises(common.Problem):
                self.call(tool, from_command=1, **args)
        self.assertEqual(common.selection(), self.config)
        self.assertFalse((self.home / "management-confirm.json").exists())

    def test_active_batch_blocks_switching_and_cleanup(self):
        self.queue.data["mcp"]["active"] = "send-in-flight"
        for tool, args in [("app_manage", dict(action="scheme", scheme="Debug")),
                           ("device_select", dict(device="SIM-B")), ("storage", dict(action="clean"))]:
            with self.subTest(tool=tool), self.assertRaises(common.Problem):
                self.ask(tool, **args)
        self.assertEqual(self.call("storage")["status"], "ok")
        self.assertEqual(self.build_info.call_count, 0)

    def test_idle_native_listener_blocks_scope_changes_until_released(self):
        # 空闲监听也绑定旧配置，连终端确认期间新建的专用线程都必须检查。
        request = self.confirmation(self.ask("device_select", device="SIM-B"))
        path = common.storage(self.config) / "queue.json"
        common.save(path, {"mcp": {"native": True, "bound": "test"}})
        with self.assertRaises(management.Refused):
            self.accept(request)
        self.queue.data["mcp"]["native"] = True
        for tool, args in [("app_add", dict(path=str(self.project))),
                           ("app_manage", dict(action="scheme", scheme="Debug")),
                           ("app_manage", dict(action="remove")), ("device_select", dict(device="SIM-B"))]:
            with self.subTest(tool=tool, args=args), self.assertRaises(management.Refused) as refusal:
                self.ask(tool, **args)
            self.assertEqual(refusal.exception.code, "busy")
        self.assertEqual(self.ask("app_manage", action="rename", name="仅改显示名称")["status"], "renamed")
        self.assertEqual(common.selection(), self.config)
        self.assertEqual(self.build_info.call_count, 0)
        self.queue.data["mcp"].update(native=False, bound="")
        common.save(path, self.queue.data)
        self.assertEqual(self.ask("app_manage", action="scheme", scheme="Debug")["status"], "selected")

    def test_storage_cleanup_ignores_user_path_and_symlinks(self):
        root = common.storage(self.config)
        (root / "DD").mkdir(parents=True)
        (root / "DD/cache").write_bytes(b"cache")
        (root / "note").write_bytes(b"keep")
        (root / "DD/note-link").symlink_to(root / "note")
        result = self.call("storage")
        self.assertEqual(result["buildCacheBytes"], 5)
        self.assertEqual(result["totalBytes"], 9)
        request = self.confirmation(self.ask("storage", action="clean", path=str(root)))
        self.assertTrue((root / "DD/cache").exists())
        self.assertEqual(self.accept(request)["buildCacheBytes"], 0)
        self.assertEqual((root / "note").read_bytes(), b"keep")
        (root / "DD").symlink_to(self.project, target_is_directory=True)
        with self.assertRaises(common.Problem):
            self.ask("storage", action="clean")
        self.assertTrue((self.project / "Shop.xcodeproj").exists())

    def test_settings_preserve_unknown_values_and_label_unavailable_features(self):
        path = self.home / "management-settings.json"
        common.save(path, {"future": "unrelated"})
        result = self.ask("settings", reply_language="en", agent="Codex", model="example",
                          reuse_conversation=False, usage_statistics=True, background_sync=True,
                          automatic_updates=True)
        self.assertEqual(common.read(path)["future"], "unrelated")
        self.assertNotIn("future", result["settings"])
        self.assertIn("automatic_updates", result["preferenceOnly"])
        self.assertFalse(management.preferences()["reuse_conversation"])
        self.assertEqual(self.call("settings")["settings"]["reply_language"], "en")
        with self.assertRaises(common.Problem):
            self.ask("settings", reuse_conversation=1)
        self.assertEqual(self.ask("settings", agent="other")["status"], "unsupportedAgent")

    def test_doctor_and_local_connection_do_not_invoke_external_agents(self):
        self.override(management.shutil, "which", return_value="fake")
        command = self.override(common, "command", return_value="version\nother")
        self.assertEqual(self.call("doctor")["status"], "ok")
        self.assertEqual(self.call("agent")["connected"], True)
        self.assertFalse(self.ask("agent", action="disconnect")["connected"])
        self.assertTrue(self.ask("agent", action="connect")["connected"])
        self.assertTrue(self.ask("agent", action="repair")["connected"])
        self.assertTrue(all(c.args[0] in (["xcodebuild", "-version"], ["codex", "--version"])
                            for c in command.call_args_list))

    def test_unknown_selection_keys_are_never_silently_dropped(self):
        unexpected = dict(self.config, extra="future")
        common.save(common.CONFIG, unexpected)
        with self.assertRaises(common.Problem):
            self.ask("device_select", device="SIM-A")
        self.assertEqual(common.read(common.CONFIG), unexpected)

    def test_malformed_preferences_do_not_inadvertently_enable_auto_wake(self):
        path = self.home / "management-settings.json"
        common.save(path, {"connected": "false"})
        with self.assertRaises(common.Problem):
            management.preferences()
        self.assertEqual(common.read(path), {"connected": "false"})

    def test_registration_stays_blocked_until_pending_recapture_is_complete(self):
        # 当前队列即使没有批次占用，等待新包复拍也不能任由其它管理命令改写目标。
        self.queue.data["items"] = {"demo": {"report": {"state": "waiting"}}}
        with self.assertRaises(management.Refused) as refusal:
            self.ask("device_select", device="SIM-B")
        self.assertEqual(refusal.exception.code, "busy")
        self.assertEqual(common.selection(), self.config)

    def test_confirm_requires_same_target_and_does_not_silently_change_agent(self):
        request = self.confirmation(self.ask("device_select", device="SIM-B"))
        changed = dict(self.config, device="DEVICE-A", platform="device", team="PERSONAL00")
        common.save(common.CONFIG, changed)
        with self.assertRaises(common.Problem):
            self.accept(request)
        self.assertEqual(common.selection(), changed)
        with self.assertRaises(management.Refused) as refusal:
            self.call("agent", action="disconnect")
        self.assertEqual(refusal.exception.code, "commandRequired")
        self.assertTrue(management.preferences()["connected"])


if __name__ == "__main__":
    unittest.main()
