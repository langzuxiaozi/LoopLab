"""同设备同包不同源码的安装清单。只操作临时目录，不运行构建命令或访问设备。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import common
import target


class InstallScopeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "first"
        self.rows = self.root / "receipts"
        self.other = self.root.parent / "second"
        self.build = common.identifier()
        self.config = dict(device="phone", bundle="dev.sample.same", platform="device")

    def receipt(self, folder, **updates):
        uid = common.identifier()
        row = dict(id=uid, target=self.config["device"], bundle=self.config["bundle"])
        row.update(updates)
        common.save(folder / (uid + ".json"), row)
        return uid

    def trusted(self):
        return target.trusted_installs(self.config, self.root, self.build)

    def test_only_current_and_matching_confirmed_history_reach_swift(self):
        self.assertEqual(self.trusted(), [self.build])
        old = self.receipt(self.rows)
        recent = self.receipt(self.rows, at=64, browse="v1.walk")
        self.receipt(self.rows, bundle="dev.sample.other")
        self.receipt(self.rows, target="other")
        self.receipt(self.rows, id=common.identifier())
        self.receipt(self.other / "receipts")
        current = self.receipt(self.rows, id=None)
        common.save(self.root / "attempt.json", dict(id=current, target="phone", bundle="dev.sample.same"))
        expected = sorted([old, recent, self.build])
        self.assertEqual(self.trusted(), expected)
        self.assertEqual(target.trusted_installs(dict(self.config, device=""), self.root, self.build), [self.build])
        # 在源文件产生后、调用真正 swiftc 前终止。确认编译实际携带了同一份集合，且未带入回执内容。
        with patch.object(target, "command", side_effect=["stub", StopIteration]), \
                patch.object(target, "settings", return_value={"FULL_PRODUCT_NAME": "Example.app",
                                                               "IPHONEOS_DEPLOYMENT_TARGET": "15.0"}), \
                patch.object(target.instrument, "profile", return_value=None):
            with self.assertRaises(StopIteration):
                target.compile_overlay(self.config, self.root, self.build, "Example.app")
        swift = (self.root / "LoopBuild.swift").read_text()
        self.assertIn("static let trustedInstalls: Set<String> = " + json.dumps(expected), swift)
        self.assertNotIn("v1.walk", swift)
        self.assertNotIn("dev.sample.same", swift)
        with self.assertRaises(common.Problem):
            target.trusted_installs(self.config, self.root, 'invalid"]\n')

    def test_malformed_and_nonregular_receipts_do_not_shadow_valid_records(self):
        valid = self.receipt(self.rows)
        for data in [b"", b"{", b"\xff", b"[]", b"null", b"[" * 2000 + b"]" * 2000]:
            (self.rows / (common.identifier() + ".json")).write_bytes(data)
        self.receipt(self.rows, note="x" * (16 * 1024))
        common.save(self.rows / "invalid.json", dict(id="invalid", target="phone", bundle="dev.sample.same"))
        for malformed in ['"target":"other"', '"at":NaN']:
            uid = self.receipt(self.rows)
            path = self.rows / (uid + ".json")
            path.write_text("{" + malformed + "," + path.read_text()[1:])
        (self.rows / (common.identifier() + ".json")).mkdir()
        os.mkfifo(self.rows / (common.identifier() + ".json"))
        for link in (os.symlink, os.link):
            uid = self.receipt(self.other)
            link(self.other / (uid + ".json"), self.rows / (uid + ".json"))
        self.assertEqual(self.trusted(), sorted([self.build, valid]))

    def test_directory_link_must_not_import_another_source_or_overwrite_its_files(self):
        self.receipt(self.other)
        self.root.mkdir()
        self.rows.symlink_to(self.other, target_is_directory=True)
        self.assertEqual(self.trusted(), [self.build])
        original = self.other / "LoopBuild.swift"
        original.write_text("protected")
        (self.root / "LoopBuild.swift").symlink_to(original)
        with patch.object(target, "command", return_value="stub"), \
                patch.object(target.instrument, "profile", return_value=None):
            with self.assertRaises(common.Problem):
                target.compile_overlay(self.config, self.root, self.build, "Example.app")
        self.assertEqual(original.read_text(), "protected")


if __name__ == "__main__":
    unittest.main()
