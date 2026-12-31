"""完全隔离的目标归属样本。所有 Xcode 和 SwiftPM 查询均由内存数据替代。"""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import agent
import common
import sends
import target_scope
import xcode


class BusinessGraphTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.base = root / "工程"
        self.project = self.base / "Shop.xcodeproj"
        self.c = dict(project=str(self.base), container=str(self.base / "Shop.xcworkspace"),
                      target="Shop", scheme="Shop", bundle="example.shop", platform="sim", device="test", team="")
        self.settings = dict(PROJECT_FILE_PATH=str(self.project), TARGET_NAME="Shop",
                             PRODUCT_BUNDLE_IDENTIFIER="example.shop", CONFIGURATION="Debug")
        for hook in (patch.object(common, "HOME", root / "data"),
                     patch.object(common, "command", side_effect=self.command),
                     patch.object(common.subprocess, "Popen", side_effect=AssertionError("禁止运行外部命令"))):
            hook.start()
            self.addCleanup(hook.stop)
        self.apps, self.pods, self.packages = {}, {}, {}
        for path in ("Shop.xcodeproj/project.pbxproj", "Pods/Pods.xcodeproj/project.pbxproj",
                     "Podfile", "Shop/Home.swift", "UI/Title.swift", "Other/App.swift",
                     "UI/Shared.swift", "build/Output.swift", "Third-Party/Other.swift", "Vendor/V.swift",
                     "Cards/Cards.podspec", "Cards/View.m", "Cards/Unused.m", "Unused/Secret.m",
                     "Pods/Remote/Remote.m", "Calendar/Package.swift", "Calendar/Sources/Day.swift",
                     "Calendar/Sources/Ignored.swift", "Calendar/Tests/Day.swift",
                     "Format/Package.swift", "Format/Sources/Date.swift"):
            self.write(path, "// source\n")
        self.write("Podfile.lock", "EXTERNAL SOURCES:\n  Cards:\n    :path: Cards\n"
                   "  Unused:\n    :path: Unused\n  Remote:\n    :git: https://example.invalid\n")
        self.target(self.apps, "Shop", "application",
                    ["Shop/Home.swift", "UI/Shared.swift", "build/Output.swift", "Third-Party/Other.swift",
                     "Vendor/V.swift", "Calendar/Package.swift"], ["UI"])
        self.target(self.apps, "Other", "application", ["Other/App.swift", "UI/Shared.swift"])
        self.target(self.apps, "UI", "framework", ["UI/Title.swift"])
        self.apps["Shop"]["buildPhases"].append("links")
        self.apps.update(links=dict(isa="PBXFrameworksBuildPhase", files=["link"]),
                         link=dict(fileRef="product"), product=dict(path="Pods_Shop.framework"),
                         package=dict(isa="XCLocalSwiftPackageReference", relativePath="Calendar"),
                         calendar=dict(package="package", productName="CalendarKit"),
                         remote=dict(isa="XCRemoteSwiftPackageReference"),
                         foreign=dict(package="remote", productName="Other"))
        self.apps["Shop"]["packageProductDependencies"] = ["calendar", "foreign"]
        self.target(self.pods, "Pods-Shop", "framework", [], ["Cards", "Remote"])
        self.pods["Pods-Shop"]["productReference"] = "product"
        self.pods["product"] = dict(path="Pods_Shop.framework")
        self.target(self.pods, "Cards", "framework", ["../Cards/View.m", "Remote/Remote.m"])
        self.target(self.pods, "Remote", "framework", ["Remote/Remote.m"])
        self.target(self.pods, "Unused", "framework", ["../Unused/Secret.m"])
        self.packages["Calendar"] = self.package("CalendarKit", "Day.swift")
        self.packages["Calendar"]["dependencies"] = [dict(type="fileSystem", path="../Format")]
        self.packages["Calendar"]["targets"][0]["product_dependencies"] = ["FormatKit"]
        self.packages["Format"] = self.package("FormatKit", "Date.swift")

    def write(self, rel, text):
        path = self.base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    @staticmethod
    def package(product, filename):
        return dict(products=[dict(name=product, type={"library": ["automatic"]}, targets=["Core"])],
                    targets=[dict(name="Core", type="library", path="Sources", sources=[filename]),
                             dict(name="Other", type="library", path="Sources", sources=["Ignored.swift"])])

    @staticmethod
    def target(table, name, kind, files, dependencies=()):
        main = table.setdefault("project", dict(mainGroup="root", targets=[]))
        main["targets"].append(name)
        group = table.setdefault("root", dict(isa="PBXGroup", children=[]))
        table[name] = dict(name=name, productType="com.apple.product-type." + kind,
                           buildPhases=[name + "-sources"], dependencies=[])
        phase = table[name + "-sources"] = dict(isa="PBXSourcesBuildPhase", files=[])
        for path in files:
            if path not in table:
                table[path] = dict(isa="PBXFileReference", path=path)
                group["children"].append(path)
            table[name + path] = dict(fileRef=path)
            phase["files"].append(name + path)
        for dependency in dependencies:
            table[name + dependency] = dict(target=dependency)
            table[name]["dependencies"].append(name + dependency)

    def command(self, args, **kwargs):
        if args[0] == "/usr/bin/plutil":
            table = self.apps if Path(args[-1]).parent == self.project else self.pods
            return json.dumps(dict(rootObject="project", objects=table))
        self.assertEqual(args[:3], ["xcrun", "swift", "package"])
        self.assertIn("--disable-automatic-resolution", args)
        self.assertFalse(Path(args[args.index("--scratch-path") + 1]).is_relative_to(self.base))
        return json.dumps(self.packages[Path(args[args.index("--package-path") + 1]).name])

    def select(self, path="."):
        xcode.pin_source(self.c, path, build_settings=self.settings)
        return set(map(str, agent.project_sources(self.c)))

    def test_root_uses_compiled_members_and_local_products_only(self):
        self.assertEqual(self.select(), {"Shop/Home.swift", "UI/Title.swift", "Cards/View.m",
                                       "Calendar/Sources/Day.swift", "Format/Sources/Date.swift"})
        self.assertEqual(set(target_scope.scoped_sources(self.c, app_only=True)), {Path("Shop/Home.swift")})
        self.assertNotEqual(target_scope.editor_root(self.c), self.base)
        # 文件成员不变的源码编辑无需重跑包解析，清单变化后必须重新登记。
        self.write("Cards/View.m", "// changed\n")
        self.assertIn(Path("Cards/View.m"), agent.project_sources(self.c))
        self.write("Format/Package.swift", "// changed manifest\n")
        self.assertRaises(common.Problem, agent.project_sources, self.c)

    def test_subdirectory_and_unlinked_local_pod(self):
        self.assertEqual(self.select("Cards"), {"View.m"})
        self.assertEqual(self.select("Calendar/Sources"), {"Day.swift"})
        self.assertRaises(common.Problem, self.select, "Unused")
        self.assertRaises(common.Problem, self.select, "Third-Party")
        self.write("Pods/Manifest.lock", "outdated")
        self.assertRaises(common.Problem, self.select)

    def test_ambiguous_product_does_not_authorize_either_package(self):
        self.apps["calendar"].pop("package")
        self.apps["second"] = dict(isa="XCLocalSwiftPackageReference", relativePath="Format")
        self.apps["project"]["packageReferences"] = ["package", "second"]
        self.packages["Format"] = self.package("CalendarKit", "Date.swift")
        self.assertEqual(self.select(), {"Shop/Home.swift", "UI/Title.swift", "Cards/View.m"})

    def test_writeback_and_conflicting_retry(self):
        self.select()
        target = SimpleNamespace(c=self.c, root=common.storage(self.c))
        q = SimpleNamespace(target=target)
        batch = dict(id=common.identifier(), owner="", revisions={}, done={})
        q.mcp = {}
        with patch.object(sends, "commit"):
            sends.take(q, batch, "test")
        work = target_scope.editor_root(self.c)
        self.assertFalse((work / "Podfile").exists())
        self.assertFalse((work / "Pods").exists())
        path = Path("Cards/View.m")
        (work / path).write_text("// revised\n", encoding="utf-8")
        self.assertEqual(sends.changes(q, batch), [str(path)])
        sends.apply_workspace(q, batch)
        self.assertEqual((self.base / path).read_text(), "// revised\n")
        self.write(path, "// human\n")
        (work / path).write_text("// retry\n", encoding="utf-8")
        sends.changes(q, batch)
        self.assertRaises(sends.Refused, sends.apply_workspace, q, batch)
        self.assertEqual((self.base / path).read_text(), "// human\n")

    def _two_edits(self):
        self.select()
        q = SimpleNamespace(target=SimpleNamespace(c=self.c, root=common.storage(self.c)), mcp={})
        batch = dict(id=common.identifier(), owner="", revisions={}, done={})
        with patch.object(sends, "commit"):
            sends.take(q, batch, "test")
        work = target_scope.editor_root(self.c)
        paths = ["Shop/Home.swift", "UI/Title.swift"]
        for path in paths:
            (work / path).write_text("// updated\r\n")
        self.assertEqual(sends.changes(q, batch), paths)
        return q, batch, [self.base / name for name in paths]

    def _interrupt(self, q, batch, destination):
        # 只中断指定业务文件的原子替换。备份、进度及其他文件仍走真实文件系统。
        import os
        replace = os.replace

        def fail(src, dst):
            if Path(dst) == destination:
                raise OSError("写入中断")
            return replace(src, dst)

        with patch.object(os, "replace", side_effect=fail), self.assertRaisesRegex(OSError, "写入中断"):
            sends.apply_workspace(q, batch)

    def test_partial_write_reloads_plan_and_preserves_user_changes(self):
        q, batch, (a, b) = self._two_edits()
        a.chmod(0o640)
        self._interrupt(q, batch, b)
        self.assertEqual(a.read_bytes(), b"// updated\r\n")
        self.assertEqual(a.stat().st_mode & 0o777, 0o640)
        first = a.stat().st_ino
        self.assertEqual(b.read_text(), "// source\n")
        # 模拟重启，队列只有中断前的批次基线。Mac 已写过的第一项不应再次覆盖。
        retry = json.loads(json.dumps(batch))
        sends.apply_workspace(q, retry)
        self.assertEqual(first, a.stat().st_ino)
        self.assertEqual(b.read_bytes(), b"// updated\r\n")
        self.assertEqual(retry["applied"], batch["staged"])
        # 编译失败后的下一次回修允许把 A 还原成原值，B 换成另一个修复。
        retry["buildFailureID"] = common.identifier()
        work = target_scope.editor_root(self.c)
        (work / "Shop/Home.swift").write_text("// source\n")
        (work / "UI/Title.swift").write_text("// rebuilt\n")
        sends.changes(q, retry)
        sends.apply_workspace(q, retry)
        self.assertEqual(a.read_text(), "// source\n")
        self.assertEqual(b.read_text(), "// rebuilt\n")

    def test_partial_write_refuses_intervening_changes(self):
        q, batch, (a, b) = self._two_edits()
        self._interrupt(q, batch, b)
        a.write_text("// restored by developer\n")
        self.assertRaises(sends.Refused, sends.apply_workspace, q, batch)
        self.assertEqual(a.read_text(), "// restored by developer\n")
        self.assertEqual(b.read_text(), "// source\n")
        # 即使用户将第一项退回初始版本，也不能把它当作尚未写入，再次覆盖。
        a.write_text("// source\n")
        self.assertRaises(sends.Refused, sends.apply_workspace, q, batch)
        self.assertEqual(a.read_text(), "// source\n")
        self.assertEqual(b.read_text(), "// source\n")

    def test_partial_write_refuses_different_editor_snapshot(self):
        q, batch, (a, b) = self._two_edits()
        self._interrupt(q, batch, b)
        (target_scope.editor_root(self.c) / "UI/Title.swift").write_text("// later\n")
        sends.changes(q, batch)
        self.assertRaises(sends.Refused, sends.apply_workspace, q, batch)
        self.assertEqual(b.read_text(), "// source\n")
