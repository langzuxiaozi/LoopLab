"""自动识别、历史复用及保存的回归。使用临时工程和独立登记表，不调用设备或 Xcode。"""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import common
import discovery
import management
import target
import target_scope
import xcode


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve() / "示例 工程"
        self.home = self.base.parent / "data"
        self.workspace = self.base / "Store.xcworkspace"
        self.pbx = self.base / "Store.xcodeproj"
        self.workspace.mkdir(parents=True)
        self.pbx.mkdir()
        (self.pbx / "project.pbxproj").write_text("example")
        self.args = SimpleNamespace(project=str(self.base), platform="device", device="TEST", scheme="",
                                    target="", source_root="", team="")
        # 容器、Scheme、Target、目录和产品均不同名。另一个 App 与当前应用共享目录，
        # 仅凭目录名或递归查找 Swift 文件都会产生错误结果。
        self.objects = dict(project=dict(mainGroup="root", targets=[]), root=dict(isa="PBXGroup", children=[]))
        self.add_target("Shop", ["界面/App.swift", "界面/首页/View.swift"])
        self.add_target("Other", ["界面/Other.swift"])
        self.products = {"Run Store": [self.row("Shop")], "Support": [self.row("Kit", PRODUCT_TYPE="framework")]}
        self.queries = []
        for hook in (patch.object(common, "HOME", self.home), patch.object(common, "CONFIG", self.home / "selection.json"),
                     patch.object(common.subprocess, "Popen", side_effect=AssertionError("不允许访问外部进程")),
                     patch.object(common, "command", side_effect=self.plutil),
                     patch.object(xcode, "command", side_effect=self.build),
                     patch.object(target, "devices", return_value=[dict(platform="device", id="TEST"),
                                                                  dict(platform="sim", id="TEST")])):
            hook.start()
            self.addCleanup(hook.stop)

    def add_target(self, name, paths):
        self.objects["project"]["targets"].append(name)
        phase = name + "-sources"
        self.objects[name] = dict(name=name, productType=xcode.APP, buildPhases=[phase])
        self.objects[phase] = dict(isa="PBXSourcesBuildPhase", files=[])
        for rel in paths:
            path = self.base / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("// app\n")
            self.objects["root"]["children"].append(rel)
            self.objects[rel] = dict(isa="PBXFileReference", path=rel)
            self.objects[name + rel] = dict(fileRef=rel)
            self.objects[phase]["files"].append(name + rel)

    def row(self, name, **extra):
        b = dict(PRODUCT_TYPE=xcode.APP, WRAPPER_EXTENSION="app", TARGET_NAME=name,
                 PRODUCT_BUNDLE_IDENTIFIER="test." + name, CONFIGURATION="Debug", LOOPLAB_SCOPE="App_" + name,
                 PLATFORM_NAME="iphoneos", IPHONEOS_DEPLOYMENT_TARGET="16.0", PROJECT_FILE_PATH=str(self.pbx),
                 DEVELOPMENT_TEAM="TARGET0001")
        b.update(extra)
        return dict(buildSettings=b)

    def build(self, args, **kwargs):
        self.assertIn("-disableAutomaticPackageResolution", args)
        self.assertNotIn("-allowProvisioningUpdates", args)
        if "-list" in args:
            return json.dumps(dict(workspace=dict(schemes=list(self.products))))
        self.assertIn("-showBuildSettings", args)
        scheme = args[args.index("-scheme") + 1]
        self.queries.append(scheme)
        if self.products[scheme] is None:
            raise common.Problem("无法查询")
        return json.dumps(self.products[scheme])

    def plutil(self, args, **kwargs):
        self.assertEqual(args[0], "/usr/bin/plutil")
        return json.dumps(dict(rootObject="project", objects=self.objects))

    def remember(self, **overrides):
        config = dict(project=str(self.base), container=str(self.workspace), platform="device", device="TEST",
                      scheme="Run Store", target="Shop", bundle="test.Shop", sourceRoot=str(self.base / "界面/首页"),
                      team="HISTORY001")
        config.update(overrides)
        management.remember(config)
        return config

    def test_automatic_readonly_workspace_and_host_members(self):
        before = {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
        result = discovery.discover(self.args)
        self.assertEqual(result["container"], str(self.workspace))
        self.assertEqual(result["schemes"], ["Run Store"])
        self.assertEqual((result["scheme"], result["target"]), ("Run Store", "Shop"))
        self.assertEqual(result["sourceRoot"], str(self.base / "界面"))
        self.assertEqual(result["signing"]["team"], "TARGET0001")
        self.assertFalse(self.home.exists())
        self.assertEqual(before, {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()})
        self.args.project = str(self.pbx)
        self.assertEqual(discovery.discover(self.args)["container"], str(self.pbx))

    def test_ambiguity_stops_at_each_level(self):
        other = self.base / "Second.xcworkspace"
        other.mkdir()
        result = discovery.discover(self.args)
        self.assertEqual(set(result["containers"]), {str(self.workspace), str(other)})
        self.assertFalse(result["container"] or self.queries)
        self.args.project = str(self.workspace)
        self.products["Second"] = [self.row("Shop"), self.row("Other")]
        options = discovery.discover(self.args)
        self.assertEqual(options["schemes"], ["Run Store", "Second"])
        self.assertFalse(options["scheme"] or options["signing"])
        self.args.scheme = "Second"
        options = discovery.discover(self.args)
        self.assertEqual(options["targets"], ["Other", "Shop"])
        self.assertFalse(options["target"] or options["sourceRoot"])
        self.args.target = "Other"
        self.assertEqual(discovery.discover(self.args)["bundle"], "test.Other")

    def test_ambiguous_query_failure_never_chooses_first_scheme(self):
        self.products["Maybe"] = None
        result = discovery.discover(self.args)
        self.assertEqual(result["schemes"], ["Maybe", "Run Store"])
        self.assertEqual(result["scheme"], "")

    def test_multiple_workspaces_require_valid_product_before_reusing_entry(self):
        (self.base / "Second.xcworkspace").mkdir()
        self.remember()
        self.assertEqual(discovery.discover(self.args)["container"], str(self.workspace))
        self.products["Run Store"] = [self.row("Shop", PRODUCT_BUNDLE_IDENTIFIER="test.changed")]
        result = discovery.discover(self.args)
        self.assertEqual(result["container"], "")
        self.assertEqual(result["targets"], [])

    def test_cli_auto_selection_is_readonly_and_preserves_save_checks(self):
        self.products["Beta"] = [self.row("Other")]
        with self.assertRaisesRegex(common.Problem, "--scheme"):
            discovery.fill_selection(self.args)
        del self.products["Beta"]
        discovery.fill_selection(self.args)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.args.project, str(self.workspace))
        self.assertEqual(self.args.scheme, "Run Store")
        self.assertEqual(self.args.target, "Shop")
        self.assertEqual(self.args.expected_bundle, "test.Shop")
        with patch.object(target, "settings", return_value=self.row("Shop", DEVELOPMENT_TEAM="TARGET0002")["buildSettings"]):
            self.assertRaises(common.Problem, target.configure, self.args)
        self.assertFalse(self.home.exists())

    def test_same_named_folder_only_grants_verified_members(self):
        self.add_target("Client", ["Client/Content.swift"])
        (self.base / "Client/Unrelated.swift").write_text("// outside the target")
        self.products = {"Dev": [self.row("Client")]}
        discovery.fill_selection(self.args)
        config = target.configure(self.args)
        self.assertEqual(target_scope.policy(config)["files"], ["Content.swift"])

    def test_exact_history_shortcut_and_team_priority(self):
        self.products["Beta"] = [self.row("Other")]
        self.products["Run Store"].append(self.row("Other"))
        self.remember(scheme="Beta", device="OTHER", target="Other", bundle="test.Other")
        history = self.remember()
        result = discovery.discover(self.args)
        self.assertEqual(self.queries, ["Run Store"])
        self.assertTrue(result["history"])
        self.assertEqual(result["target"], "Shop")
        self.assertEqual(result["sourceRoot"], history["sourceRoot"])
        self.assertEqual(result["signing"]["team"], "TARGET0001")
        self.products["Run Store"][0]["buildSettings"]["DEVELOPMENT_TEAM"] = ""
        self.assertEqual(discovery.discover(self.args)["signing"]["team"], history["team"])

    def test_bundle_change_does_not_reuse_history_or_team(self):
        self.remember()
        self.products["Run Store"] = [self.row("Shop", PRODUCT_BUNDLE_IDENTIFIER="test.New", DEVELOPMENT_TEAM="")]
        result = discovery.discover(self.args)
        self.assertFalse(result["history"])
        self.assertEqual(result["signing"]["source"], "choose")
        self.assertEqual(result["sourceRoot"], str(self.base / "界面"))
        self.products["Second"] = [self.row("Other")]
        self.assertEqual(discovery.discover(self.args)["scheme"], "")

    def test_stale_or_conflicting_root_requires_confirmed_choice(self):
        self.remember(sourceRoot=str(self.base / "失效"))
        result = discovery.discover(self.args)
        self.assertEqual(result["sourceRoot"], "")
        self.assertEqual(result["sourceRoots"], [str(self.base / "界面")])
        self.remember()
        self.remember(sourceRoot=str(self.base))
        result = discovery.discover(self.args)
        self.assertEqual(result["sourceRoot"], "")
        self.args.source_root = "界面/首页"
        self.assertEqual(discovery.discover(self.args)["sourceRoot"], str(self.base / "界面/首页"))
        self.args.source_root = ".."
        self.assertRaises(common.Problem, discovery.discover, self.args)

    def test_simulator_rechecks_bundle_and_excludes_another_app_in_same_directory(self):
        self.args.platform = "sim"
        self.products["Run Store"] = [self.row("Shop", PLATFORM_NAME="iphonesimulator")]
        result = discovery.discover(self.args)
        self.assertIsNone(result["signing"])
        self.args.scheme, self.args.target = result["scheme"], result["target"]
        self.args.source_root, self.args.expected_bundle = result["sourceRoot"], "test.changed"
        self.assertRaises(common.Problem, target.configure, self.args)
        self.assertFalse(self.home.exists())
        self.args.expected_bundle = result["bundle"]
        config = target.configure(self.args)
        self.assertEqual(target_scope.policy(config)["files"], ["App.swift", "首页/View.swift"])

    def test_explicit_folder_cannot_grant_unrelated_files(self):
        (self.base / "Unrelated").mkdir()
        (self.base / "Unrelated/Secret.swift").write_text("// not in target")
        self.args.source_root = "Unrelated"
        self.assertRaises(common.Problem, discovery.discover, self.args)
        self.assertFalse(self.home.exists())
