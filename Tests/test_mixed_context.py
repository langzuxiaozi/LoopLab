"""在独立临时目录验证大工程、混编边界、诊断白名单和原生会话隔离。"""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import agent
import common
import instrument
import native_agent
import native_rpc
import observations
import source_locations
import source_scope


def demo():
    app = common.ROOT / "Bookshelf"
    return dict(project=str(app), container=str(app / "Bookshelf.xcworkspace"), target="Bookshelf",
                sourceRoot=str(app / "Bookshelf"), scheme="Bookshelf", bundle="dev.looplab.sample.bookshelf")


class MixedTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()

    def test_product_scope_selects_only_business_and_keeps_original_rules(self):
        config = demo()
        self.assertTrue(source_scope.enabled(config, "mixed"))
        self.assertTrue(source_scope.enabled(config, "diagnostics"))
        self.assertEqual(set(agent.project_sources(config)), {Path(name) for name in (
            "ReadingController.h", "ReadingController.m", "Application.swift", "Library.swift",
            "Bookshelf-Bridging-Header.h")})
        self.assertEqual(native_agent.revision(), hashlib.sha256(native_rpc.RULES.encode()).hexdigest())
        self.assertNotEqual(native_agent.revision(config), native_agent.revision())
        for key in ("target", "scheme", "bundle", "sourceRoot", "container"):
            mismatch = dict(config, **{key: "other"})
            self.assertEqual(native_agent.revision(mismatch), native_agent.revision())
            self.assertFalse(source_scope.enabled(mismatch, "diagnostics"))

    def test_readonly_routing(self):
        self.assertEqual(instrument.resume_argument(demo(), "library.tide"), "bookshelf-route=library.tide")
        self.assertEqual(instrument.resume_argument(demo(), "--edit"), "")

    def test_skip_dependencies_and_machine_generated_code(self):
        for path in ("Pods/UI.m", "Generated/Code.h", "LibraryTests/Other.m", "X-Swift.h", "Model.generated.m",
                     "Pkg/Package.swift", "Pkg/Helper.m", "Local/SDK.podspec", "Local/Private.h", ".secret.m", "Lib.mm",
                     "App.m", "App.h", "App.swift"):
            common.save_bytes(self.folder / path, b"// placeholder")
        (self.folder / "Link.h").symlink_to(self.folder / "App.h")
        self.assertEqual(list(agent.sources(self.folder)), [Path("App.swift")])
        self.assertEqual(set(agent.sources(self.folder, True)), {Path("App.m"), Path("App.h"), Path("App.swift")})

    def test_only_direct_objc_strings_are_candidates(self):
        raw = ('// view.text = @"ignored";\r\n'
               '/* view.accessibilityIdentifier = @"key"; */\n'
               'label.accessibilityIdentifier = @"key";\n'
               '[label setText:@"读书笔记"];\n'
               'other.text = @"拼" @"接";')
        tickets = [dict(id="a", elements=[dict(identifier="key", label="读书笔记"),
                                           dict(identifier="", label="读书笔记"), dict(identifier="", label="拼")])]
        files = {Path("Notes.m"): raw, Path("Notes.h"): raw}
        matches = source_locations.locate(self.folder, tickets, files)["a"]
        self.assertEqual([(m["line"], m["kind"], m["match"]) for m in matches],
                         [(3, "candidate", "identifier"), (4, "candidate", "label")])
        files[Path("Twin.m")] = '[a setAccessibilityIdentifier:@"key"];'
        self.assertEqual(source_locations.locate(self.folder, tickets, files)["a"][0]["kind"], "ambiguous")

    def test_large_project_and_changed_snapshot(self):
        # 实际写入超过旧限制的 1024 份混编文件。一个文件变更不影响另一个文件的延迟读取。
        data = b"//" + b"a" * 16384 + b"\r\n"
        for n in range(1024):
            (self.folder / (str(n) + (".swift" if n % 2 else ".m"))).write_bytes(data)
        snapshot = agent.sources(self.folder, mixed=True)
        self.assertIsInstance(snapshot, source_scope.Sources)
        self.assertEqual(len(snapshot), 1024)
        (self.folder / "0.m").write_bytes(b"// changed")
        self.assertEqual(snapshot[Path("1.swift")].encode(), data)
        with self.assertRaises(common.Problem):
            _ = snapshot[Path("0.m")]

    def test_batches_and_language_separation(self):
        for n in range(130):
            (self.folder / ("%03d.swift" % n)).write_text("import SwiftUI\n// view %d" % n)
        (self.folder / "Notes.m").write_text("// SwiftUI")
        calls = []
        def parse(root, files):
            calls.append(len(files))
            return [[] for _ in files]
        with patch.object(instrument, "parse", side_effect=parse):
            self.assertEqual(len(list(instrument._parsed_views(self.folder, self.folder))), 130)
        self.assertEqual(calls, [64, 64, 2])

    def test_existing_objc_and_header_are_backed_up(self):
        for name in ("Book.m", "Book.h"):
            (self.folder / name).write_bytes(b"// first\r\n")
        before = agent.sources(self.folder, True)
        updated = {key: "// second\r\n" for key in before}
        archive = self.folder / ".backup"
        agent.apply_edits(self.folder, before, updated, archive, mixed=True)
        self.assertEqual(agent.sources(self.folder, True), updated)
        self.assertEqual((archive / "before/Book.h").read_bytes(), b"// first\r\n")

    def test_observation_boundary(self):
        event = dict(kind="tap", secondsAgo=60)
        log = dict(kind="editor_focus", secondsAgo=30)
        data = dict(trail=[event] * 20, logs=[log] * 12, keyboard=[0, 510, 393, 342],
                    hierarchy=["UIWindow", "UIStackView", "UILabel"])
        sent = dict(sent=True, observations=data)
        self.assertEqual(observations.permitted(demo(), sent), {"observations": data})
        self.assertFalse(observations.permitted(demo(), dict(sent, sent=False)))
        self.assertFalse(observations.permitted(dict(demo(), target="Other"), sent))
        for bad in (dict(trail=[event] * 21), dict(trail=[dict(event, secondsAgo=61)]),
                    dict(logs=[dict(log, secondsAgo=31)]), dict(logs=[dict(log, message="raw")]),
                    dict(logs=[dict(log, kind="editor_focus extra")]), dict(logs=[dict(log, kind={})]),
                    dict(hierarchy=["SecretView"]), dict(keyboard=[True,0,40,40]), dict(text="personal")):
            self.assertFalse(observations.valid(dict(data, **bad)))
