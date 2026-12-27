"""用临时链接模拟 Xcode 对工程根目录的别名，不依赖特定系统目录布局。"""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
from instrument import _compiler_paths


class CompilerPaths(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.project = base / "App Sources"
        self.project.mkdir()
        self.alias = base / "Xcode"
        self.alias.symlink_to(self.project, target_is_directory=True)
        self.rows = []
        # 第三个文件在工程目录之外，不能沿用当前工程的别名。
        for path in (self.project / "View.swift", self.project / "Row.m", base / "Other.swift"):
            path.touch()
            self.rows.append({"type": "file", "name": str(path), "external-contents": str(base / path.name)})

    def generate(self, root):
        rows, digest = self.rows.copy(), hashlib.sha256()
        _compiler_paths(rows, {"SRCROOT": str(root)}, digest)
        return rows, digest.digest()

    def test_same_files_with_compiler_spelling(self):
        rows, digest = self.generate(self.alias)
        self.assertEqual(rows[:3], self.rows)
        self.assertEqual(rows[3:], [dict(row, name=str(self.alias / Path(row["name"]).name))
                                    for row in self.rows[:2]])
        self.assertEqual(self.generate(self.alias), (rows, digest))
        self.assertNotEqual(digest, self.generate(self.project)[1])

    def test_no_alias_needed(self):
        # 缺少绝对目录、包含上跳或使用正常物理路径时不扩展任何映射。
        for root in (".", self.alias / "..", self.project):
            self.assertEqual(self.generate(root), (self.rows, hashlib.sha256().digest()))
