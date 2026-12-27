"""无业务 ID 的临时标记测试。只使用内存源码和临时索引，不访问设备、签名或模型。"""
import hashlib
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import common
import instrument
import workflow
from source_locations import locate, verified_site


class UnidentifiedControls(unittest.TestCase):
    file = Path("Views/地点.swift")
    raw = 'Text("杭州漫游").font(.headline)\r\n'.encode()

    @staticmethod
    def site(raw, offset=0):
        # 模拟 SwiftSyntax 回传的 UTF-8 位置。真实工具链的结构读取由 verify_sites.py 检验。
        return dict(start=offset, end=offset + 4, argument=offset + len(raw.rstrip()), constructor="Text",
                    owner=["HStack", "body", "Guide"], parts=[], line=1, column=1)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        self.build = common.identifier()
        self.index = self.work / "sources" / (self.build + ".json")
        _, entries = instrument.transform(self.file, self.raw, [self.site(self.raw)], b"")
        self.token, self.row = next(iter(entries.items()))
        self.key, = self.row["parts"]

    def test_view_key_can_move_but_cannot_be_reused_for_another_file_or_new_sibling(self):
        self.assertRegex(self.key, r"^ll6\.Text\.[a-p]{16}$")
        renamed = 'Text("标题已改").font(.body)\n'.encode()
        _, moved = instrument.transform(self.file, renamed, [self.site(renamed)], b"")
        self.assertNotIn(self.token, moved)
        self.assertEqual(next(iter(moved.values()))["parts"], [self.key])
        _, other = instrument.transform(Path("Other.swift"), self.raw, [self.site(self.raw)], b"")
        self.assertNotEqual(next(iter(other.values()))["parts"], [self.key])
        _, repeated = instrument.transform(self.file, self.raw * 2,
                                           [self.site(self.raw), self.site(self.raw, len(self.raw))], b"")
        keys = {entry["parts"][0] for entry in repeated.values()}
        self.assertEqual(len(keys), 2)
        self.assertNotIn(self.key, keys)

    def test_only_a_valid_versioned_constructor_can_match(self):
        index = dict(version=2, sites={self.token: self.row})
        self.assertEqual(verified_site(index, self.token, self.key), self.row)
        self.assertIsNone(verified_site(index["sites"], self.token, self.key))
        for update in [dict(constructor=["Text"]), dict(constructor="Image"), dict(parts=["ll6.", ""]),
                       dict(constructor="Anything"), dict(parts=["ll6.Text.invalid"])]:
            altered = dict(version=2, sites={self.token: dict(self.row, **update)})
            self.assertIsNone(verified_site(altered, self.token, self.key))
        self.assertIsNone(verified_site(index, self.token, self.key + ".other"))

    def test_old_file_digest_and_wrong_columns_cannot_supply_an_exact_result(self):
        element = dict(identifier=self.key, site=self.token, label="")
        request = dict(id="title", installID=self.build, elements=[element])
        for text, column in [(self.raw.decode(), 2), ("\n" + self.raw.decode(), 1)]:
            common.save(self.index, dict(version=2, sites={self.token: dict(self.row, column=column)}))
            self.assertEqual(locate(self.work, [request], {self.file: text}), {"title": []})

    def test_row_reference_requires_a_valid_parent_site_and_instance_key(self):
        # 同一个 Swift 声明可用于多个业务行；缺少实例后缀或索引关系损坏时不能给出精确位置。
        parent = "aabbccddeeff0011"
        row = dict(self.row, row=parent)
        owner = dict(file=str(self.file), sha256=self.row["sha256"], parts=["guide.place.", ""])
        key = self.key + "." + hashlib.sha256(b"guide.place.longjing").hexdigest()[:32]
        index = dict(version=2, sites={self.token: row, parent: owner})
        self.assertEqual(verified_site(index, self.token, key), row)
        for value in [self.key, self.key + ".longjing", key[:-1], key + "a", key.replace("Text", "Image")]:
            self.assertIsNone(verified_site(index, self.token, value))
        for bad in [None, dict(owner, file="Other.swift"), dict(owner, sha256="old"),
                    dict(owner, parts=["static"]), dict(owner, constructor="Text")]:
            altered = dict(version=2, sites={self.token: row, parent: bad})
            self.assertIsNone(verified_site(altered, self.token, key))
        common.save(self.index, index)
        element = dict(identifier=key, site=self.token, label="", role="SwiftUI · Text（动态行）")
        request = dict(id="title", installID=self.build, elements=[element])
        hit, = locate(self.work, [request], {self.file: self.raw.decode()})["title"]
        self.assertEqual((hit["kind"], hit["line"], hit["match"]), ("exact", 1, "constructor"))
        element["role"] = "SwiftUI · 重复实例"
        uncertain, = locate(self.work, [request], {self.file: self.raw.decode()})["title"]
        self.assertEqual(uncertain["kind"], "ambiguous")

    def test_new_build_requires_same_row_identity_and_current_child_site(self):
        # 编译更换源码位置后，票据中旧 site 不能直接当作复拍依据。只有当前子声明、
        # 相同结构和同一业务行同时匹配，才允许保存本轮的验收证据。
        uid = common.identifier()
        old_site = "0011223344556677"
        parent = "9876543210fedcba"
        index = {self.token: dict(self.row, row=parent),
                 parent: dict(file=str(self.file), sha256=self.row["sha256"], parts=["guide.place.", ""])}
        common.save(self.index, dict(version=2, sites=index))
        target = SimpleNamespace(root=self.work, local=self.work / "out")
        path = target.local / (uid + ".2.match.json")
        last = dict(number=2, installID=self.build)
        key = self.key + "." + hashlib.sha256(b"guide.place.longjing").hexdigest()[:32]
        other = self.key + "." + hashlib.sha256(b"guide.place.creek").hexdigest()[:32]
        ticket = dict(id=uid, installID=common.identifier(), elements=[dict(site=old_site, identifier=key)])
        item = dict(ticket=ticket)
        proof = dict(last, id=uid, identifier=key, site=self.token)
        for wrong in [dict(identifier=other), dict(site=parent), dict(site=old_site), dict(identifier=self.key)]:
            common.save(path, dict(proof, **wrong))
            self.assertFalse(workflow.confirm_frame(target, item, last))
            self.assertNotIn("matched", item)
        common.save(path, proof)
        self.assertTrue(workflow.confirm_frame(target, item, last))
        self.assertEqual(item["matched"], proof)

    def test_file_without_any_identifier_gets_only_a_virtual_marker(self):
        # 不允许依赖文件中恰好出现 accessibilityIdentifier 这个词才能进入解析阶段。
        raw = b"import SwiftUI\n" + self.raw
        original = self.work / self.file
        original.parent.mkdir()
        original.write_bytes(raw)
        target = dict(sourceRoot=str(self.work), project=str(self.work))
        marker = self.site(self.raw, len(b"import SwiftUI\n"))
        with patch.object(instrument, "parse", return_value=[[marker]]) as parse:
            flags = instrument.swift_flags(target, dict(LOOPLAB_SCOPE="TEST"), self.work, self.build)
        parse.assert_called_once_with(self.work, [raw.decode()])
        self.assertIn("-vfsoverlay", flags[0])
        self.assertEqual(original.read_bytes(), raw)
        mapped = (self.work / "mapped" / self.file).read_bytes()
        self.assertIn(b".font(.headline).__ll6View(", mapped)
        self.assertIn(self.key.encode(), mapped)
        self.assertIn(b"\r\n", mapped)

    def test_virtual_source_changes_invalidate_only_the_affected_swift_flags(self):
        # 验证编译器映射升级的条件。业务源码、路径与构建目录固定，只有临时映射
        # 解析到的位置发生变化。单纯更换安装号则不应给 Swift 增加新的编译输入。
        folder = self.work / "App"
        cache = self.work / "Build"
        source = folder / self.file
        source.parent.mkdir(parents=True)
        header = b"import SwiftUI\n"
        raw = header + self.raw + self.raw
        source.write_bytes(raw)
        config = dict(sourceRoot=str(folder), project=str(folder))
        first = self.site(self.raw, len(header))
        second = self.site(self.raw, len(header) + len(self.raw))

        def flags(sites):
            with patch.object(instrument, "parse", return_value=[sites]):
                return instrument.swift_flags(config, dict(LOOPLAB_SCOPE="TEST"), cache, common.identifier())

        initial = flags([first])
        changed = flags([first, second])
        self.assertNotEqual(initial[0], changed[0], "映射已变，Swift 驱动仍会沿用上一版对象")
        self.assertEqual(changed, flags([first, second]))
        self.assertEqual(initial, flags([first]))
        self.assertEqual(initial[1:], changed[1:])
        self.assertEqual(flags([]), [])
        self.assertEqual(source.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
