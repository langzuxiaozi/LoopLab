"""隔离验证 Xcode 容器、构建设置和编辑范围。所有目录与查询结果均为临时样本。"""
import json
from pathlib import Path
import plistlib
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import common
import management
import target
import xcode


class XcodeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="looplab-xcode-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / "示例 工程"
        self.project.mkdir()
        self.container = self.project / "Store.xcodeproj"
        self.workspace = self.project / "Store.xcworkspace"
        self.config = dict(project=str(self.project), scheme="Store Debug", platform="device",
                           device="TEST-DEVICE", team="TESTTEAM00")
        # 即使将来模块更换了执行命令的入口，也不允许这些测试意外访问任何外部进程。
        for obj, name, kwargs in [
            (common, "HOME", dict(new=self.root / "data")),
            (common, "CONFIG", dict(new=self.root / "data" / "selection.json")),
            (common.subprocess, "Popen", dict(side_effect=AssertionError("本测试禁止启动外部程序"))),
        ]:
            hook = patch.object(obj, name, **kwargs)
            hook.start()
            self.addCleanup(hook.stop)

    @staticmethod
    def row(name="Store", **changes):
        # 按 -showBuildSettings -json 的形状返回一行。构造名称、作用域、Bundle 各自独立的样本。
        values = dict(PRODUCT_TYPE="com.apple.product-type.application", WRAPPER_EXTENSION="app",
                      TARGET_NAME=name, LOOPLAB_SCOPE="application_Project_" + name,
                      PLATFORM_NAME="iphoneos", CONFIGURATION="Debug",
                      PRODUCT_BUNDLE_IDENTIFIER="dev.tests." + name, IPHONEOS_DEPLOYMENT_TARGET="17.0")
        values.update(changes)
        return {"target": name, "buildSettings": values}

    def source(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "View.swift").write_text("struct View {}\n", encoding="utf-8")
        return folder

    def test_discovery_ignores_nested_and_hidden_entries_and_prefers_workspace(self):
        (self.project / "Pods" / "Pods.xcodeproj").mkdir(parents=True)
        (self.project / ".cache.xcworkspace").mkdir()
        with self.assertRaises(common.Problem):
            xcode.project_file(self.config)
        self.container.mkdir()
        self.assertEqual(xcode.project_file(self.config), self.container)
        self.workspace.mkdir()
        self.assertEqual(xcode.project_file(self.config), self.workspace)
        # 显式指定 .xcodeproj 后，同目录有工作区也不能改变构建入口。
        self.assertEqual(xcode.project_file(dict(self.config, container=str(self.container))), self.container)
        self.assertEqual(xcode.container_flag(self.container), "-project")
        self.assertEqual(xcode.container_flag(self.workspace), "-workspace")
        with self.assertRaises(common.Problem):
            xcode.container_flag(self.project)

    def test_duplicate_entries_require_explicit_choice(self):
        for path in (self.container, self.workspace):
            with self.subTest(extension=path.suffix):
                path.mkdir()
                (self.project / ("Other" + path.suffix)).mkdir()
                with self.assertRaises(common.Problem):
                    xcode.project_file(self.config)
                self.assertEqual(xcode.project_file({"project": str(path)}), path)
                self.assertEqual(xcode.project_file(dict(self.config, container=str(path))), path)

    def test_internal_workspace_foreign_container_and_links_are_rejected(self):
        internal = self.container / "project.xcworkspace"
        internal.mkdir(parents=True)
        foreign = self.root / "Other.xcworkspace"
        foreign.mkdir()
        self.workspace.symlink_to(foreign, target_is_directory=True)
        for config in (self.config, {"project": str(internal)}, {"project": str(self.workspace)},
                       dict(self.config, container=str(foreign)), {"project": ""}):
            with self.subTest(config=config), self.assertRaises(common.Problem):
                xcode.project_file(config)

    def test_inspect_uses_selected_container_without_automatic_package_updates(self):
        for path, kind in ((self.container, "project"), (self.workspace, "workspace")):
            path.mkdir()
            schemes = ["Store Debug", "副本"]
            output = json.dumps({kind: {"schemes": schemes}})
            with self.subTest(kind=kind), patch.object(xcode, "command", return_value=output) as query:
                self.assertEqual(xcode.inspect(str(path)), {"container": str(path), "schemes": schemes})
                args = query.call_args.args[0]
                self.assertEqual(args[args.index("-" + kind) + 1], path)
                for flag in ("-list", "-json", "-skipPackageUpdates", "-disableAutomaticPackageResolution"):
                    self.assertIn(flag, args)

    def test_settings_ignores_dependencies_and_requires_a_unique_app(self):
        # 多目标 Scheme 中即使依赖排在 App 之前，也只能选中可运行的应用。
        dependencies = [self.row("Pods", PRODUCT_TYPE="com.apple.product-type.library.static"),
                        self.row("Package", WRAPPER_EXTENSION="framework"), {}]
        primary, second = self.row(), self.row("Preview")
        rows = dependencies + [primary, second]
        self.assertEqual(xcode.app_settings(dependencies + [primary], self.config), primary["buildSettings"])
        self.assertEqual(xcode.app_settings(rows, dict(self.config, target="Preview")), second["buildSettings"])
        for candidates, name in ((dependencies, ""), (rows, ""), (rows, "Unknown"), (rows, "Pods"),
                                 (rows + [primary], "Store")):
            with self.subTest(count=len(candidates), name=name), self.assertRaises(common.Problem):
                xcode.app_settings(candidates, dict(self.config, target=name))

    def test_distinct_target_names_cannot_share_a_link_scope(self):
        # Xcode 标识符归一化可能将不同标点映射为相同字符。显式指定 Target 也不能消除这种冲突。
        config = dict(self.config, target="Store")
        other = self.row("Preview", LOOPLAB_SCOPE="application_Project_Store")
        with self.assertRaises(common.Problem):
            xcode.app_settings([self.row(), other], config)
        for scope in ("", "Bad.Scope", "$(OTHER_LDFLAGS)"):
            with self.subTest(scope=scope), self.assertRaises(common.Problem):
                xcode.app_settings([self.row(LOOPLAB_SCOPE=scope)], config)

    def test_watch_companion_does_not_compete_with_ios_host_or_bypass_signing(self):
        # 两个平台都可能包含 application 产品。Watch 使用自身最低版本，不能拿
        # Pods 工程的 iOS 默认值作为宿主门槛，也不能漏掉配套产品的签名约束。
        for platform, sdk, watch_sdk in (("device", "iphoneos", "watchos"),
                                         ("sim", "iphonesimulator", "watchsimulator")):
            config = dict(self.config, platform=platform)
            host = self.row(PLATFORM_NAME=sdk, IPHONEOS_DEPLOYMENT_TARGET="15.0")
            watch = self.row("StoreWatch", PLATFORM_NAME=watch_sdk, WATCHOS_DEPLOYMENT_TARGET="10.0",
                             IPHONEOS_DEPLOYMENT_TARGET="13.0")
            pod = self.row("WatchPod", PLATFORM_NAME=watch_sdk, PRODUCT_TYPE="com.apple.product-type.framework",
                           WRAPPER_EXTENSION="framework", IPHONEOS_DEPLOYMENT_TARGET="13.0")
            rows = [watch, pod, host]
            with self.subTest(platform=platform):
                self.assertIs(xcode.app_settings(rows, config), host["buildSettings"])
                with self.assertRaises(common.Problem):
                    xcode.app_settings(rows, dict(config, target="StoreWatch"))
                with self.assertRaises(common.Problem):
                    xcode.app_settings(rows, config, provisioning=True)

    def test_provisioning_is_limited_to_one_profile_bearing_product(self):
        # 选择一个 Target 不会改变 -allowProvisioningUpdates 的 Scheme 级语义。
        config = dict(self.config, target="Store")
        base = self.row()
        framework = self.row("Atlas", WRAPPER_EXTENSION="framework", PRODUCT_TYPE="framework")
        self.assertEqual(xcode.app_settings([base,framework],config,True),base["buildSettings"])
        for other in (self.row("Another"), self.row("Widget",WRAPPER_EXTENSION="appex"),
                      self.row("Service",WRAPPER_EXTENSION="bundle",PROVISIONING_PROFILE_REQUIRED="YES")):
            with self.assertRaises(common.Problem):
                xcode.app_settings([base,other],config,True)
            self.assertEqual(xcode.app_settings([base,other],config),base["buildSettings"])

    def test_pinned_container_cannot_be_redirected_by_parent_link(self):
        self.workspace.mkdir()
        config = dict(self.config, container=str(self.workspace))
        moved = self.root / "其他项目"
        self.project.rename(moved)
        self.project.symlink_to(moved, target_is_directory=True)
        with self.assertRaises(common.Problem):
            xcode.project_file(config)

    def test_nested_dependencies_are_excluded_even_below_a_selected_app(self):
        import agent
        self.workspace.mkdir()
        config = dict(self.config,container=str(self.workspace),target="Store")
        (self.project/"Podfile").touch()
        app=self.source(self.project/"Store")
        for marker in ("Package.swift","Local.podspec","Local.podspec.json"):
            folder=app/"Vendor"/marker.split(".")[-1]
            source=self.source(folder/"Sources")
            (folder/marker).touch()
            with self.assertRaises(common.Problem):
                xcode.pin_source(dict(config),str(source))
        xcode.pin_source(config)
        self.assertEqual(list(agent.sources(app)),[Path("View.swift")])

    def test_debug_platform_minimum_os_and_bundle_are_rechecked(self):
        for values in (dict(CONFIGURATION="Release"), dict(PLATFORM_NAME="macosx"),
                       dict(PLATFORM_NAME="iphonesimulator"), dict(IPHONEOS_DEPLOYMENT_TARGET="14.9"),
                       dict(IPHONEOS_DEPLOYMENT_TARGET=""), dict(IPHONEOS_DEPLOYMENT_TARGET="invalid"),
                       dict(PRODUCT_BUNDLE_IDENTIFIER=""), dict(PRODUCT_BUNDLE_IDENTIFIER="dev.$(NAME)")):
            with self.subTest(values=values), self.assertRaises(common.Problem):
                xcode.app_settings([self.row(**values)], self.config)
        with self.assertRaises(common.Problem):
            xcode.app_settings([self.row()], dict(self.config, bundle="dev.other"))
        sim = self.row(PLATFORM_NAME="iphonesimulator", IPHONEOS_DEPLOYMENT_TARGET="18.1")
        config = dict(self.config, platform="sim", bundle="dev.tests.Store")
        self.assertEqual(xcode.app_settings([sim], config), sim["buildSettings"])

    def test_invalid_deployment_version_cannot_pass_by_major_number_alone(self):
        # 只检查首段会把未展开的变量或错误的次版本误判为受支持的 iOS 版本。
        for value in (None, 15, "15.", "17.", "17.bad", "18..1", "18.$(MINOR)"):
            with self.subTest(version=value), self.assertRaises(common.Problem):
                xcode.app_settings([self.row(IPHONEOS_DEPLOYMENT_TARGET=value)], self.config)

    def test_overlay_follows_selected_app_deployment_target_without_overriding_xcode(self):
        # 拦截外部命令，分别记录 Swift、Objective-C 和最终 Xcode 构建使用的参数。
        # 另一个 App 故意排在前面，避免误用 Scheme 中第一个产品的版本。
        self.container.mkdir()
        for platform, sdk, suffix in (("device", "iphoneos", ""), ("sim", "iphonesimulator", "-simulator")):
            for version in ("15.0", "15.4.1", "16.7", "17.0", "18.1"):
                c = dict(self.config, platform=platform, target="Store", bundle="dev.tests.Store")
                other = self.row("Other", PLATFORM_NAME=sdk, IPHONEOS_DEPLOYMENT_TARGET="17.2")
                app = self.row(PLATFORM_NAME=sdk, IPHONEOS_DEPLOYMENT_TARGET=version,
                               FULL_PRODUCT_NAME="Store.app")
                # 最后一个命令仅捕获构建参数，不运行编译或安装。
                with self.subTest(platform=platform, version=version), \
                        patch.object(xcode, "command", return_value=json.dumps([other, app])), \
                        patch.object(target, "command", side_effect=["sdk", "", "", StopIteration]) as command, \
                        patch.object(target.instrument, "profile", return_value=None):
                    with self.assertRaises(StopIteration):
                        target.compile_overlay(c, self.root / "build", common.identifier(), "Store.app", unsigned=True)
                    lookup, swift, clang, build = [call.args[0] for call in command.call_args_list]
                    self.assertEqual(lookup[lookup.index("--sdk") + 1], sdk)
                    self.assertIn("-warnings-as-errors", swift)
                    self.assertIn("-Werror", clang)
                    self.assertNotIn("-sdk", build)
                    for args, compiler in ((swift, "swiftc"), (clang, "clang")):
                        self.assertEqual(args[1], compiler)
                        self.assertEqual(args[args.index("-target") + 1], "arm64-apple-ios" + version + suffix)
                    self.assertFalse(any(str(arg).startswith("IPHONEOS_DEPLOYMENT_TARGET=") for arg in build))

    def test_build_and_query_select_destination_without_overriding_targets(self):
        self.workspace.mkdir()
        derived = self.root / "临时 构建"
        for platform, sdk in (("sim", "iphonesimulator"), ("device", "iphoneos")):
            config = dict(self.config, platform=platform, container=str(self.workspace))
            output = json.dumps([self.row(PLATFORM_NAME=sdk)])
            with self.subTest(platform=platform), patch.object(xcode, "command", return_value=output) as query:
                self.assertEqual(xcode.settings(config, derived)["TARGET_NAME"], "Store")
                build = xcode.build_args(config, derived)
                self.assertEqual(query.call_args.args[0], build + ["-showBuildSettings", "-json"])
                for flag, value in [("-workspace", self.workspace), ("-scheme", "Store Debug"),
                                    ("-destination", "id=TEST-DEVICE"), ("-configuration", "Debug"),
                                    ("-derivedDataPath", derived)]:
                    self.assertEqual(build[build.index(flag) + 1], value)
                # 传 NO 同样会覆盖业务设置。这里检查没有传入任何强制值。
                self.assertNotIn("-sdk", build)
                for name in ("SDKROOT", "ONLY_ACTIVE_ARCH", "ARCHS", "IPHONEOS_DEPLOYMENT_TARGET",
                             "WATCHOS_DEPLOYMENT_TARGET", "SWIFT_TREAT_WARNINGS_AS_ERRORS",
                             "GCC_TREAT_WARNINGS_AS_ERRORS"):
                    self.assertFalse(any(str(arg).startswith(name + "=") for arg in build))
                self.assertIn(xcode.SCOPE, build)
                self.assertIn("-skipPackageUpdates", build)
                self.assertIn("-disableAutomaticPackageResolution", build)
        self.assertIn("generic/platform=iOS", xcode.build_args(self.config, derived, unsigned=True))
        self.assertIn("generic/platform=iOS Simulator",
                      xcode.build_args(dict(self.config, platform="sim"), derived, unsigned=True))

    def test_existing_warnings_do_not_override_successful_build_or_skip_signing(self):
        # 用临时产物模拟一次带警告的真机构建。只有链接符号与签名检查都完成后才能返回。
        import shlex
        self.container.mkdir()
        root = self.root / "build"
        products = root / "DD" / "Products"
        app = products / "Store.app"
        app.mkdir(parents=True)
        (app / "Store").touch()
        config = dict(self.config, container=str(self.container), target="Store", bundle="dev.tests.Store")
        info = dict(CFBundleIdentifier=config["bundle"], CFBundleExecutable="Store")
        (app / "Info.plist").write_bytes(plistlib.dumps(info))
        settings = self.row(FULL_PRODUCT_NAME=app.name, TARGET_BUILD_DIR=str(products))
        commands = []

        def fake_command(args, **kwargs):
            commands.append(args[0])
            if args[0] == "xcodebuild":
                link = shlex.join(["clang", str(root / "Markup.o"), str(root / "Bootstrap.o"),
                                   "-o", str(app / "Store")])
                kwargs["log"].write_text("Pods: warning: shared dependency\n" * 4 +
                                         "warning: language mode was overridden\n" + link + "\n")
            if args[0] == "nm":
                return "_LoopLabStart"
            return "sdk"

        with patch.object(xcode, "command", return_value=json.dumps([settings])), \
                patch.object(target, "command", side_effect=fake_command), \
                patch.object(target, "verify_development_team") as signing, \
                patch.object(target.instrument, "profile", return_value=None):
            self.assertEqual(target.compile_overlay(config, root, common.identifier(), app.name), app)
            signing.assert_called_once_with(app, config["team"])
        self.assertEqual(commands[-2:], ["nm", "codesign"])
        summary = common.read(root / "build-warnings.json")
        self.assertEqual(summary["count"], 5)
        self.assertEqual(len(summary["examples"]), 3)

    def test_xcodebuild_failure_stops_before_verification_or_installation(self):
        # 工程自己开启的警告转错误和真实构建错误都以 xcodebuild 的失败结果为准。
        self.container.mkdir()
        config = dict(self.config, container=str(self.container), target="Store", bundle="dev.tests.Store")
        settings = self.row(FULL_PRODUCT_NAME="Store.app")
        with patch.object(xcode, "command", return_value=json.dumps([settings])), \
                patch.object(target, "command", side_effect=["sdk", "", "", common.Problem("构建失败")]), \
                patch.object(target.instrument, "profile", return_value=None), \
                patch.object(target, "verify_link") as verify:
            with self.assertRaisesRegex(common.Problem, "构建失败"):
                target.compile_overlay(config, self.root / "build", common.identifier(), "Store.app")
            verify.assert_not_called()

    def test_diagnostics_do_not_mistake_objective_c_selectors_for_errors(self):
        # 编译器常把带 error: 参数的方法声明作为警告上下文重复输出。
        source = "- (BOOL)validate:(UIImage *)image error:(NSError *)error;"
        first = "/tmp/示例 工程/Home.m:2183:19: error: Invalid preprocessing directive"
        second = "/tmp/示例 工程/Home.m:2187:6: error: Invalid preprocessing directive"
        lines = [first, *([source] * 12), second, first, "** BUILD FAILED **"]
        self.assertEqual(common._failure_summary(lines), first + "\n" + second)
        for diagnostic in ("error: missing file", "clang: error: compilation failed",
                           "Header.h:12: fatal error: file not found", "xcodebuild: error: scheme missing",
                           "NSLocalizedFailureReason = device unavailable"):
            self.assertEqual(common._failure_summary([source, diagnostic, source]), diagnostic)
        self.assertEqual(common._failure_summary([source, "Command failed", source]), "Command failed")

    def test_link_and_signing_settings_inherit_dependency_values(self):
        # 只定义所选作用域的变量。未命中该变量的 Pods、Package 和其他产品须保留原参数。
        settings = self.row()["buildSettings"]
        key = settings["LOOPLAB_SCOPE"]
        module, bootstrap = self.project / "Overlay.o", self.project / "Bootstrap.o"
        for platform, unsigned in (("device", False), ("sim", False), ("device", True)):
            with self.subTest(platform=platform, unsigned=unsigned):
                args = xcode.scoped_overrides(dict(self.config, platform=platform), settings, module,
                                              bootstrap, unsigned)
                values = dict(arg.split("=", 1) for arg in args)
                self.assertEqual(len(values), len(args))
                self.assertEqual(values["LL_LINK_" + key], f'"{module}" "{bootstrap}"')
                self.assertEqual(values["OTHER_LDFLAGS"], "$(inherited) $(LL_LINK_$(LOOPLAB_SCOPE))")
                for name, value in (("DEVELOPMENT_TEAM", self.config["team"]), ("CODE_SIGN_STYLE", "Automatic"),
                                    ("CODE_SIGN_IDENTITY", "Apple Development")):
                    if platform == "device" and not unsigned:
                        self.assertEqual(values[f"LL_{name}_{key}"], value)
                        self.assertEqual(values[name], f"$(LL_{name}_$(LOOPLAB_SCOPE):default=$(inherited))")
                    else:
                        self.assertNotIn(name, values)
                self.assertEqual(values.get("CODE_SIGNING_ALLOWED"), "NO" if unsigned else None)

    def registration(self):
        """同一工作区的两个设备共用业务目标，查询和登记必须使用完全相同的构建设置。"""
        self.workspace.mkdir()
        folder = self.source(self.project / "Store")
        old = dict(self.config, device="other-phone", target="Store", bundle="dev.tests.Store",
                   container=str(self.workspace), sourceRoot=str(folder))
        args = SimpleNamespace(project=str(self.workspace), scheme=self.config["scheme"],
                               target="Store", device=self.config["device"], platform="device")
        hook = patch.object(target, "devices", return_value=[dict(platform="device", id=args.device)])
        hook.start()
        self.addCleanup(hook.stop)
        return args, old

    def test_effective_app_team_beats_history_and_other_targets(self):
        args, old = self.registration()
        management.remember(old)
        rows = [self.row("Other", DEVELOPMENT_TEAM="WRONG00001"),
                self.row("Pod", PRODUCT_TYPE="framework", DEVELOPMENT_TEAM="WRONG00002"),
                self.row(DEVELOPMENT_TEAM="TARGET0001")]
        with patch.object(xcode, "command", return_value=json.dumps(rows)) as command:
            preview = target.signing_info(args)
            self.assertEqual((preview["source"], preview["team"]), ("target", "TARGET0001"))
            self.assertFalse(any("DEVELOPMENT_TEAM=" in str(a) for a in command.call_args.args[0]))
            self.assertEqual(target.configure(args)["team"], "TARGET0001")
            args.target = ""
            with self.assertRaisesRegex(common.Problem, "唯一"):
                target.signing_info(args)
        self.assertFalse(common.CONFIG.exists())

    def test_reuse_only_identical_workspace_scheme_target_and_product(self):
        args, old = self.registration()
        for key, value in [("target", "Other"), ("scheme", "Other"),
                           ("container", str(self.container)), ("bundle", "dev.other"),
                           ("platform", "sim")]:
            management.remember(dict(old, **{key: value}))
        with patch.object(target, "settings", return_value=self.row()["buildSettings"]):
            self.assertEqual(target.signing_info(args)["source"], "choose")
            with self.assertRaisesRegex(common.Problem, "开发团队"):
                target.configure(args)
            management.remember(old)
            management.remember(dict(old, device="second-phone"))
            self.assertEqual(target.signing_info(args)["source"], "history")
            self.assertEqual(target.configure(args), dict(old, device=args.device))
            management.remember(dict(old, team="TARGET0001"))
            result = target.signing_info(args)
            self.assertEqual(result["team"], "")
            self.assertEqual(set(result["candidates"]), {"TARGET0001", old["team"]})
            with self.assertRaisesRegex(common.Problem, "开发团队"):
                target.configure(args)
            args.team = "target0001"
            self.assertEqual(target.configure(args)["team"], "TARGET0001")

    def test_bad_xcode_team_does_not_silently_reuse_old_value(self):
        args, old = self.registration()
        management.remember(old)
        with patch.object(target, "settings", return_value=self.row(DEVELOPMENT_TEAM="$(TEAM)")["buildSettings"]):
            result = target.signing_info(args)
            self.assertEqual((result["source"], result["team"]), ("invalid", ""))
            with self.assertRaises(common.Problem):
                target.configure(args)

    def test_preview_cannot_change_target_bundle_or_team_at_save(self):
        args, old = self.registration()
        management.remember(old)
        args.expected_signing = json.dumps([old["target"], old["bundle"], old["team"]])
        with patch.object(target, "settings", return_value=self.row()["buildSettings"]) as settings:
            self.assertEqual(target.configure(args)["team"], old["team"])
            self.assertEqual(settings.call_count, 1)
            for change in [dict(TARGET_NAME="Other"), dict(PRODUCT_BUNDLE_IDENTIFIER="dev.other"),
                           dict(DEVELOPMENT_TEAM="NEWTEAM001")]:
                settings.return_value = self.row(**change)["buildSettings"]
                with self.assertRaisesRegex(common.Problem, "重新读取"):
                    target.configure(args)

    def test_existing_manual_signature_is_never_changed_to_automatic(self):
        b = self.row(DEVELOPMENT_TEAM=self.config["team"], CODE_SIGN_STYLE="Manual",
                     CODE_SIGN_IDENTITY="iPhone Developer", PROVISIONING_PROFILE_SPECIFIER="Keep")["buildSettings"]
        args = xcode.scoped_overrides(self.config, b, "module", "boot", False)
        self.assertFalse(any("TEAM" in a or "SIGN" in a or "PROFILE" in a for a in args))
        for original in ("", "OTHER00001"):
            b["DEVELOPMENT_TEAM"] = original
            args = xcode.scoped_overrides(self.config, b, "module", "boot", False)
            self.assertTrue(any("DEVELOPMENT_TEAM" in a for a in args))
            self.assertFalse(any("CODE_SIGN" in a or "PROVISIONING_PROFILE" in a for a in args))

    def test_voyage_default_identity_is_preserved_when_filling_blank_team(self):
        # 行旅手记未声明团队和签名方式，但真机 SDK 会给出默认的证书名称。
        b = self.row(CODE_SIGN_IDENTITY="iPhone Developer")["buildSettings"]
        args = xcode.scoped_overrides(self.config, b, "module", "boot", False)
        self.assertIn("LL_CODE_SIGN_STYLE_" + b["LOOPLAB_SCOPE"] + "=Automatic", args)
        self.assertFalse(any("CODE_SIGN_IDENTITY" in a for a in args))

    def test_simulator_ignores_team_and_history(self):
        args, _ = self.registration()
        args.platform, args.team = "sim", "STALE00001"
        with patch.object(target, "devices", return_value=[dict(platform="sim", id=args.device)]), \
             patch.object(target, "settings", return_value=self.row()["buildSettings"]), \
             patch.object(management, "apps", side_effect=AssertionError("不应读取签名登记")):
            self.assertEqual(target.configure(args)["team"], "")

    def test_link_verifies_selected_binary_in_both_xcode_layouts(self):
        # 路径含空格，日志也有设置回显，不能用字符串包含或最后一条 Ld 作判断。
        import shlex
        app = self.project / "Store.app"
        app.mkdir()
        log = self.root / "build.log"
        objects = (self.project / "Markup.o", self.project / "Bootstrap.o")
        for name in ("Store", "Store.debug.dylib"):
            product = app / name
            product.touch()
            log.write_text("LL_LINK_Store = Markup.o Bootstrap.o\n" +
                           shlex.join(["clang", *map(str, objects), "-o", str(product)]) + "\n")
            with patch.object(target, "command", return_value="_main\n_LoopLabStart") as nm:
                target.verify_link(log,app,"Store",objects)
                nm.assert_called_once_with(["nm","-gjU",product])
            with patch.object(target, "command", return_value="_main"), self.assertRaises(common.Problem):
                target.verify_link(log,app,"Store",objects)

    def test_link_rejects_second_product_or_only_one_object(self):
        import shlex
        app = self.project / "Store.app"
        app.mkdir()
        host = app / "Store"
        host.touch()
        log = self.root / "build.log"
        objects = (self.project / "Markup.o", self.project / "Bootstrap.o")
        def link(output, inputs):
            return shlex.join(["clang", *map(str, inputs), "-o", str(output)]) + "\n"
        for value in ("", link(host,objects[:1]),
                      link(host,objects) + link(self.project/"Other.app"/"Other",objects)):
            log.write_text(value)
            with self.assertRaises(common.Problem):
                target.verify_link(log,app,"Store",objects)

    def test_pin_source_prefers_target_folder_and_accepts_explicit_subdirectory(self):
        self.workspace.mkdir()
        config = dict(self.config, container=str(self.workspace), target="Store")
        primary = self.source(self.project / "Store")
        explicit = self.source(self.project / "应用" / "界面")
        xcode.pin_source(config)
        self.assertEqual(config["sourceRoot"], str(primary))
        xcode.pin_source(config, str(explicit))
        self.assertEqual(config["sourceRoot"], str(explicit))

    def test_only_plain_flat_projects_can_default_to_project_root(self):
        self.container.mkdir()
        self.workspace.mkdir()
        self.source(self.project)
        config = dict(self.config, container=str(self.container), target="Store")
        xcode.pin_source(config)
        self.assertEqual(config["sourceRoot"], str(self.project))
        with self.assertRaises(common.Problem):
            xcode.pin_source(dict(config, container=str(self.workspace)))

    def test_top_level_swift_file_does_not_authorize_a_nested_app_implicitly(self):
        # 存在一份根目录源文件时仍可能是多 App 工程，自动回退到根目录会跨越业务代码边界。
        self.container.mkdir()
        self.source(self.project)
        inner = self.source(self.project / "应用" / "主程序")
        config = dict(self.config, container=str(self.container), target="Store")
        with self.assertRaises(common.Problem):
            xcode.pin_source(dict(config))
        xcode.pin_source(config, str(inner))
        self.assertEqual(config["sourceRoot"], str(inner))

    def test_pin_source_rejects_links_dependencies_empty_and_foreign_folders(self):
        self.workspace.mkdir()
        config = dict(self.config, container=str(self.workspace), target="Store")
        foreign = self.source(self.root / "其他项目")
        link = self.project / "链接"
        link.symlink_to(foreign, target_is_directory=True)
        empty = self.project / "空目录"
        empty.mkdir()
        (empty / "View.swift").symlink_to(foreign / "View.swift")
        rejected = [foreign, link, empty, self.project / "不存在"]
        for name in ("Pods", "DerivedData", ".build", "Carthage", "Store.xcodeproj"):
            rejected.append(self.source(self.project / name))
        for manifest in ("Podfile", "Package.swift"):
            dependency = self.source(self.project / ("包含" + manifest))
            (dependency / manifest).touch()
            rejected.append(dependency)
        for folder in rejected:
            with self.subTest(folder=folder), self.assertRaises(common.Problem):
                xcode.pin_source(dict(config), str(folder))


if __name__ == "__main__":
    unittest.main()
