"""只用临时目录验证分片索引与逐文件解析缓存，不调用 Xcode。"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import common
import instrument
import site_index
import source_locations
import swift_cache


class BuildIndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.build = common.identifier()
        self.path = self.root / "sources" / (self.build + ".json")
        self.site = "ab" * 8
        self.parent = "cd" * 8
        self.key = "ll6.Text." + "a" * 16
        self.instance = self.key + "." + "b" * 32
        self.text = 'Text("杭州")'
        self.entry = dict(file="Page.swift", line=1, column=1, constructor="Text", parts=[self.key],
                          row=self.parent, sha256=hashlib.sha256(self.text.encode()).hexdigest())
        self.entries = {self.site: self.entry,
                        self.parent: dict(file="Page.swift", parts=["card.", ""], sha256=self.entry["sha256"])}

    def write_shards(self):
        with patch.object(site_index, "INLINE_SITES", 1):
            site_index.write(self.root, self.build, self.entries)
        self.assertEqual(common.read(self.path)["version"], 3)
        return source_locations.installation_index(self.root, self.build)

    def test_roundtrip_inline_shards_and_cross_shard_parent(self):
        site_index.write(self.root, self.build, self.entries)
        original = dict(version=2, sites=self.entries)
        self.assertEqual(source_locations.installation_index(self.root, self.build), original)
        index = self.write_shards()
        self.assertEqual(dict(index["sites"]), self.entries)
        element = dict(site=self.site, identifier=self.instance, label="")
        ticket = dict(id="example", installID=self.build, elements=[element])
        hits = source_locations.locate(self.root, [ticket], {Path("Page.swift"): self.text})
        self.assertEqual(hits["example"][0]["kind"], "exact")
        self.assertIsNone(source_locations.verified_site(dict(version=3, sites=self.entries),
                                                       self.site, self.instance))

    def test_missing_corrupt_or_swapped_shard_cannot_prove_an_instance(self):
        self.write_shards()
        directory = self.path.with_suffix("")
        src, dst = sorted(directory.glob("*.json"))
        good = dst.read_bytes()
        for value in (src.read_bytes(), good + b" ", None):
            if value is None:
                dst.unlink()
            else:
                dst.write_bytes(value)
            index = source_locations.installation_index(self.root, self.build)
            self.assertIsNone(source_locations.verified_site(index, self.site, self.instance))
        dst.symlink_to(src)
        index = source_locations.installation_index(self.root, self.build)
        self.assertIsNone(source_locations.verified_site(index, self.site, self.instance))

    def test_invalid_manifest_is_not_a_legacy_index(self):
        self.write_shards()
        manifest = common.read(self.path)
        for changes in (dict(build=common.identifier()), dict(shards={"../": {}}), dict(shards=[])):
            common.save(self.path, dict(manifest, **changes))
            self.assertEqual(source_locations.installation_index(self.root, self.build), {})

    def test_oversize_shard_prevents_publication(self):
        with patch.object(site_index, "SHARD_LIMIT", 32), self.assertRaises(common.Problem):
            self.write_shards()
        self.assertFalse(self.path.exists())


class SwiftCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.version = "test-1"
        self.calls = []
        (self.root / "lib/swift/host/SwiftParser.swiftmodule").mkdir(parents=True)
        mock = patch.object(instrument, "command", side_effect=self.run_parser)
        mock.start()
        self.addCleanup(mock.stop)

    def run_parser(self, args, **kwargs):
        if args[:2] == ["xcrun", "--find"]:
            return str(self.root / "bin/swiftc")
        if "--version" in args:
            return self.version
        if "-o" in args:
            args[-1].touch()
            return ""
        texts = json.loads(kwargs["stdin"])
        self.calls.append(texts)
        return json.dumps([dict(sites=[dict(line=i + 1)], skipped={"sample": i})
                           for i in map(len, texts)])

    def test_misses_are_ordered_and_keys_include_source_mode_and_parser(self):
        def parse(texts, **kwargs):
            return instrument.parse(self.root, texts, **kwargs)

        diagnostics = []
        first = parse(["a", "bb", "a"], diagnostics=diagnostics)
        self.assertEqual(diagnostics, [{"sample": 1}, {"sample": 2}, {"sample": 1}])
        self.assertEqual(self.calls, [["a", "bb"]])
        self.assertEqual(parse(["bb", "a"]), [first[1], first[0]])
        parse(["bb", "a\n"])
        self.assertEqual(self.calls, [["a", "bb"], ["a\n"]])
        parse(["a"], uikit=True)
        self.version = "test-2"
        parse(["a"])
        self.assertEqual(self.calls[2:], [["a"], ["a"]])

    def test_invalid_cache_entry_is_rebuilt_and_oversize_rows_are_not_cached(self):
        instrument.parse(self.root, ["abc"])
        cached, = list((self.root / "swift-parsed").rglob("*.cache"))
        cached.write_bytes(b"corrupt")
        instrument.parse(self.root, ["abc"])
        self.assertEqual(len(self.calls), 2)
        with patch.object(swift_cache, "BUCKET_BYTES", 1):
            for _ in range(2):
                instrument.parse(self.root, ["def"])
        self.assertEqual(len(self.calls), 4)

    def test_unexpected_record_count_does_not_pollute_cache(self):
        def truncated(args, **kwargs):
            return "[]" if "stdin" in kwargs else self.run_parser(args, **kwargs)

        with patch.object(instrument, "command", side_effect=truncated), self.assertRaises(common.Problem):
            instrument.parse(self.root, ["abc"])
        instrument.parse(self.root, ["abc"])
        self.assertEqual(self.calls, [["abc"]])

    def test_cache_budget_evicts_only_generated_entries(self):
        # 三个键强制落入同一桶，避免依赖摘要碰撞才触发淘汰路径。
        keep = self.root / "note.txt"
        keep.write_text("external")
        for i in range(3):
            key = f"{i:064x}"
            with patch.object(swift_cache, "BUCKET_FILES", 2):
                swift_cache._store(self.root / (key + ".cache"), key, dict(sites=[], skipped={}))
        rows = list(self.root.glob("*.cache"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(keep.read_text(), "external")
        self.assertIsNone(swift_cache._load(rows[0], rows[1].stem))
        with patch.object(swift_cache, "BUCKET_BYTES", rows[0].stat().st_size):
            key = "a" * 64
            swift_cache._store(self.root / (key + ".cache"), key, dict(sites=[], skipped={}))
            self.assertEqual(list(self.root.glob("*.cache")), [self.root / (key + ".cache")])
