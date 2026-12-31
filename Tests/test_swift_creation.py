"""Swift/UIKit 创建锚点。真实 Swift 编译器测试仅在提供 SwiftSyntax 时运行。"""
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Tools"))
import common
import instrument
import source_locations
import target_scope
import workflow

SOURCE = """import UIKit
final class Home {
    let title = UIKit.UILabel()
    func make() -> UILabel {
        /* 中文 */ let detail = UILabel()
        detail.text = "hello"
        return detail
    }
    lazy var subtitle: UILabel = {
        let label = UILabel()
        label.text = "lazy"
        return label
    }()
    func fromFactory() -> UIView {
        let existing = UIView()
        return existing
    }
}
"""
# 这些声明单独编译均合法。对比程序同时放一个可安全包装的构造器，
# 避免“整份文件全跳过”也误报测试通过。
CONTEXTS = """import UIKit
@frozen public struct Card { public let title = UILabel() }
func make(_ UILabel: () -> UIKit.UILabel) -> UIView {
    let title = UILabel()
    return title
}
func wrap(_ factory: () -> UILabel) -> UILabel {
    let make = { (UILabel: () -> UIKit.UILabel) in
        let child = UILabel()
        return child
    }
    return make(factory)
}
class Other { let safe = UILabel() }
"""

PATH = Path("Home.swift")
OPTION = "LOOPLAB_SWIFT_UIKIT_CREATION"


class SwiftCreationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.install = common.identifier()

    def test_requires_opt_in_and_registered_host(self):
        files = {PATH: SOURCE}
        with patch.dict(os.environ, {OPTION: "0"}), patch.object(instrument, "parse") as parse:
            self.assertEqual(list(instrument._parsed_views(self.root, self.root, files)), [])
            os.environ[OPTION] = "1"
            with patch.object(instrument.agent, "sources", return_value=files):
                self.assertEqual(list(instrument._parsed_views(self.root, self.root)), [])
            parse.assert_not_called()

    def test_source_and_instance_checks(self):
        def build(text):
            raw = text.encode()
            start = raw.index(b"title")
            arg = raw.index(b"UIKit.UILabel")
            record = dict(start=start, end=start+5, argument=arg, line=raw[:start].count(b"\n")+1,
                          column=9, parts=[], creationType="UILabel", owner=["class:Home", "title"],
                          creationEnd=raw.index(b")", arg)+1)
            _, entries = instrument.transform(PATH, raw, [record], b"")
            return next(iter(entries.items()))

        site, entry = build(SOURCE)
        key, = entry["parts"]
        moved = "// 新版本\n" + SOURCE
        new_site, new_entry = build(moved)
        self.assertNotEqual(site, new_site)
        self.assertEqual(entry["parts"], new_entry["parts"])
        index = dict(version=2, sites={site: entry})
        common.save(self.root/"sources"/(self.install+".json"), index)
        element = dict(identifier=key, site=site, label="", role="UIKit · 创建 · UILabel")
        uid = common.identifier()
        ticket = dict(id=uid, installID=self.install, elements=[element])

        def hits(text):
            return source_locations.locate(self.root, [ticket], {PATH: text})[uid]

        self.assertEqual(hits(SOURCE), [dict(elementIndex=0, kind="exact", match="creation",
                                            file="Home.swift", line=3, column=9)])
        self.assertEqual(hits(moved), [])
        self.assertIsNone(source_locations.verified_site(index, site, key.replace("llswift", "llobjc")))
        self.assertIsNone(source_locations.verified_site({site: entry}, site, key))
        for change in (dict(language="objc"), dict(objcAnchor="creation"), dict(token="a()")):
            bad = dict(version=2, sites={site: dict(entry, **change)})
            self.assertIsNone(source_locations.verified_site(bad, site, key))

        target = SimpleNamespace(root=self.root, local=self.root)
        last = dict(number=1, installID=common.identifier())
        common.save(self.root/"sources"/(last["installID"]+".json"), dict(version=2, sites={new_site:new_entry}))
        proof = dict(last, id=uid, identifier=key, site=new_site)
        dest = self.root/f"{uid}.1.match.json"
        common.save(dest, proof)
        self.assertFalse(workflow.confirm_frame(target, dict(ticket=ticket), last))
        common.save(dest, dict(proof, manual=True))
        self.assertTrue(workflow.confirm_frame(target, dict(ticket=ticket), last))
        element["role"] = "UIKit · 重复实例"
        self.assertEqual(hits(SOURCE)[0]["kind"], "ambiguous")
        self.assertFalse(workflow.confirm_frame(target, dict(ticket=ticket), last))

    def test_creation_tickets_cannot_fall_back_to_legacy_proof(self):
        uid = common.identifier()
        box = [0, 0, .2, .2]
        element = dict(label="", rect=box, identifier="llswift."+"a"*20)
        ticket = dict(id=uid, installID=self.install, kind="fix", sent=True, created=0, rect=box,
                      note="标题", context="", screen="", elements=[element])
        last = dict(number=1, installID=common.identifier())
        target = SimpleNamespace(root=self.root, local=self.root)
        for role in ("UIKit · 创建 · UILabel", "UIKit · 重复实例"):
            element["role"] = role
            self.assertFalse(workflow.valid_ticket(ticket, uid))
            self.assertFalse(workflow.confirm_frame(target, dict(ticket=ticket), last))
            element["site"] = "b"*16
            self.assertTrue(workflow.valid_ticket(ticket, uid))
            del element["site"]
        element["role"] = "UILabel"
        self.assertTrue(workflow.valid_ticket(ticket, uid))
        self.assertTrue(workflow.confirm_frame(target, dict(ticket=ticket), last))

    def test_coverage_for_missing_tools_and_manifest_entries(self):
        config = dict(sourceRoot=str(self.root))
        manifest = self.root/"args.json"
        common.save(manifest, {})
        files = {PATH: SOURCE, Path("Other.swift"): "struct Value {}", Path("Home.m"): "// no flags"}
        with patch.dict(os.environ, {OPTION:"1", "LOOPLAB_OBJC_AST_ARGUMENTS":str(manifest)}), \
             patch.object(instrument, "edit_root", return_value=self.root), \
             patch.object(target_scope, "scoped_sources", return_value=files), \
             patch.object(instrument, "command", return_value=str(self.root/"missing/bin/swiftc")):
            self.assertEqual(instrument.swift_flags(config, {}, self.root, self.install), [])
        report = common.read(self.root/"creation-coverage.json")
        self.assertEqual((report["anchors"], report["coveredFiles"], report["totalFiles"]), (0, 0, 3))
        self.assertEqual(report["skipped"], dict(noFullUIKitImport=1, missingSwiftParser=1, missingArguments=1))

    @unittest.skipUnless(shutil.which("swiftc"), "requires Swift toolchain")
    def test_real_parser_and_host_vfs(self):
        # Linux 的 Swift 工具链没有 xcrun。仅替换查找工具链的步骤。
        compiler = Path(shutil.which("swiftc"))
        if sys.platform == "darwin":
            compiler = Path(common.command(["xcrun", "--find", "swiftc"]))
        if not (compiler.parent.parent/"lib/swift/host/SwiftParser.swiftmodule").exists():
            self.skipTest("requires SwiftParser")

        def command(args, **kwargs):
            if args[:2] == ["xcrun", "--find"]:
                return str(compiler)
            if args[0] == "xcrun":
                args = [compiler, *args[2:]]
            return common.command(args, **kwargs)

        mixed = """import UIKit
import SwiftUI
struct Page: View {
    var body: some View { Text("title").accessibilityIdentifier("page.title") }
    func load() {
        let button = UIButton(type: .system)
        let icon = UIImageView(
            image: loadImage())
        if flag { let dup = UILabel() }
        if flag { let dup = factory() }
        let a = UIView(), b = UIView()
        let custom = CustomLabel()
        let later = { let inner = UIView(); return inner }
        // let fake = UILabel()
    }
}
"""
        with patch.object(instrument, "command", side_effect=command):
            self.assertEqual(instrument.parse(self.root, [SOURCE]), [[]])
            unsafe = [
                "import UIKit\n@inlinable public func f() -> UILabel { let x = UILabel(); return x }",
                "import class UIKit.UILabel\nfunc f() { let x = UILabel() }",
                "import UIKit\nclass C { let __llUIKitCreation = 42; let x = UILabel() }",
                "import UIKit\nclass C { func UILabel() -> UIKit.UILabel { cached }; func f() { let x = UILabel() } }",
                "import UIKit\nclass C { lazy var x = { let a = UILabel(); return other }() }",
                "import UIKit\nclass C { lazy var x = { var a = UILabel(); return a }() }",
                "import UIKit\nclass C { let a = UILabel(",
            ]
            diagnostics = []
            self.assertEqual(instrument.parse(self.root, unsafe, uikit=True, diagnostics=diagnostics),
                             [[] for _ in unsafe])
            self.assertEqual([next(iter(d)) for d in diagnostics],
                             ["unsupportedContext", "noFullUIKitImport", "helperConflict", "shadowedType",
                              "unsupportedContext", "unsupportedContext", "syntaxError"])
            diagnostics = []
            contexts, = instrument.parse(self.root, [CONTEXTS], uikit=True, diagnostics=diagnostics)
            self.assertEqual([row["owner"][-1] for row in contexts], ["safe"])
            self.assertEqual(diagnostics, [dict(frozenStorage=1, shadowedType=2)])
            guarded, _ = instrument.transform(Path("Contexts.swift"), CONTEXTS.encode(), contexts, b"")
            (self.root/"Original.swift").write_text(CONTEXTS)
            (self.root/"Guarded.swift").write_bytes(guarded)
            records, = instrument.parse(self.root, [mixed], uikit=True)
            data, entries = instrument.transform(PATH, mixed.encode(), records, b"// SwiftUI helper")
            self.assertEqual({e.get("token") for e in entries.values()}, {None, "button", "icon"})
            self.assertEqual(data.count(b"loadImage()"), 1)
            self.assertIn(b"__ll5ID", data)
            self.assertIn(b"// SwiftUI helper", data)
            source = self.root/PATH
            source.write_bytes(SOURCE.encode())
            cache = self.root/"cache"
            cache.mkdir()
            with patch.dict(os.environ, {OPTION:"1"}), \
                 patch.object(instrument, "edit_root", return_value=self.root), \
                 patch.object(target_scope, "scoped_sources", return_value={PATH:SOURCE}) as scoped:
                config = dict(sourceRoot=str(self.root))
                flags = instrument.swift_flags(config, dict(LOOPLAB_SCOPE="App"), cache, self.install)
                scoped.assert_called_once_with(config, app_only=True)
            self.assertEqual(source.read_bytes(), SOURCE.encode())
            mapped = (cache/"mapped"/PATH).read_bytes()
            self.assertNotIn(b"SwiftUI", mapped)
            self.assertNotIn(b"accessibilityIdentifier", mapped)
            entries = source_locations.installation_index(cache, self.install)["sites"]
            self.assertEqual({e["token"] for e in entries.values()}, {"title", "detail", "label", "existing"})
            coverage = common.read(cache/"creation-coverage.json")
            self.assertEqual((coverage["anchors"], coverage["coveredFiles"], coverage["totalFiles"]), (4, 1, 1))
            site, entry = next((k, v) for k, v in entries.items() if v["token"] == "detail")
            self.assertEqual(entry["column"], SOURCE.splitlines()[4].encode().index(b"detail")+1)
            if sys.platform == "linux":
                self.run_stub(compiler, flags, site, entry["parts"][0])

    def run_stub(self, compiler, flags, site, key):
        # Linux 替代 UIKit 和 Objective-C 关联存储，实际编译并链接项目的绑定及 VFS 源码。
        (self.root/"UIKit.swift").write_text("""
@_exported import Foundation
public class UIView: NSObject {
    public var accessibilityIdentifier: String?
    public var bindings: [UInt: Any] = [:]
}
public class UILabel: UIView { public var text: String? }
public enum Policy { case OBJC_ASSOCIATION_RETAIN_NONATOMIC }
public func objc_setAssociatedObject(_ view: UIView, _ key: UnsafeRawPointer, _ value: Any, _ policy: Policy) {
    view.bindings[UInt(bitPattern: key)] = value
}
public func objc_getAssociatedObject(_ view: UIView, _ key: UnsafeRawPointer) -> Any? {
    view.bindings[UInt(bitPattern: key)]
}
""")
        (self.root/"Factory.swift").write_text("""
import UIKit
extension Home {
    func UIView() -> UIKit.UIView { UIKit.UIView() }
}
""")
        (self.root/"main.swift").write_text(f"""
import UIKit
@testable import LoopLabMarkup
MainActor.assumeIsolated {{
let home = Home()
let view = home.make()
precondition(home.subtitle === home.subtitle && home.subtitle.text == "lazy")
precondition(loopLabCreation(home.subtitle) != nil)
precondition(loopLabCreation(home.fromFactory()) == nil)
loopLabSwiftCreation(view, "0000000000000000", "llswift.aaaaaaaaaaaaaaaaaaaa")
precondition(view.text == "hello" && view.accessibilityIdentifier == nil)
precondition(loopLabCreation(home.title) != nil)
precondition(loopLabCreation(view)?.site == "{site}")
precondition(loopLabCreation(view)?.identifier == "{key}")
view.accessibilityIdentifier = "business.title"
precondition(loopLabCreation(view) == nil && view.accessibilityIdentifier == "business.title")
}}
""")

        def compile_swift(*args):
            common.command([compiler, "-warnings-as-errors", "-I", ".", *args], cwd=self.root)

        compile_swift("-emit-module", "-emit-object", "-parse-as-library", "UIKit.swift")
        for path in ("Original.swift", "Guarded.swift"):
            compile_swift("-typecheck", path)
        compile_swift("-emit-module", "-emit-object", "-parse-as-library", "-enable-testing",
                      "-module-name", "LoopLabMarkup", "-DDEBUG", "-DLOOPLAB_TARGET_SCOPE",
                      ROOT/"Overlay/ObjCAnchor.swift", "-o", "Anchor.o")
        swift_flags = shlex.split(flags[0].split("=", 1)[1])
        compile_swift(*swift_flags, self.root/PATH, "Factory.swift", "main.swift", "UIKit.o", "Anchor.o", "-o", "sample")
        common.command([self.root/"sample"], cwd=self.root)
