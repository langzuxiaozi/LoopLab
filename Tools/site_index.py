"""安装索引的小文件格式与分片格式。索引只由 Mac 生成，设备仅持有 16 位 site。"""
from collections import OrderedDict, defaultdict
from collections.abc import Mapping
import hashlib
import json
import re

from common import Problem, save_bytes, valid_id

INLINE_SITES = 16384
INLINE_LIMIT = 16 << 20
SHARD_LIMIT = 2 << 20
_SITE = re.compile(r"[0-9a-f]{16}")


def _bytes(path, limit):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("索引路径或大小不符")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("索引超出限制")
    return raw


def _publish(path, raw, limit):
    # 保存前和回读时采用同样的字节上限。不能让覆盖率显示成功，却在验收时整份丢失。
    if len(raw) > limit:
        raise Problem("源码索引分片过大，请缩小宿主范围后重新构建")
    if path.resolve() != path:
        raise Problem("源码索引不能使用链接")
    save_bytes(path, raw)
    if _bytes(path, limit) != raw:
        raise Problem("源码索引写入后校验失败，请检查构建缓存")


def write(root, build, entries):
    if not valid_id(build) or any(not _SITE.fullmatch(site) for site in entries):
        raise Problem("无效的安装号或源码索引键")
    path = root / "sources" / (build + ".json")
    # 小工程继续生成版本 2。大工程直接分片，避免先把数十万条记录拼成一份超大 JSON。
    if len(entries) <= INLINE_SITES:
        raw = json.dumps(dict(version=2, sites=entries), ensure_ascii=False, indent=2).encode()
        if len(raw) <= INLINE_LIMIT:
            _publish(path, raw, INLINE_LIMIT)
            return
    groups = defaultdict(dict)
    for site, row in entries.items():
        groups[site[:2]][site] = row
    shards = {}
    for prefix, rows in groups.items():
        raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
        digest = hashlib.sha256(raw).hexdigest()
        # 按内容命名让同一次安装的重试不会覆盖旧清单仍在引用的数据。
        _publish(path.with_suffix("") / f"{prefix}-{digest}.json", raw, SHARD_LIMIT)
        shards[prefix] = dict(digest=digest, count=len(rows))
    # 清单是提交点。前面的写入中断时，读取端不会把半套分片当作完整安装。
    payload = json.dumps(dict(version=3, build=build, shards=shards)).encode()
    _publish(path, payload, INLINE_LIMIT)


class ShardedSites(Mapping):
    """以 site 查记录，可跨片跟随动态行的父 site。只保留最近四片，随本次查询释放。"""

    def __init__(self, directory, shards):
        if not isinstance(shards, dict) or not 1 <= len(shards) <= 256:
            raise ValueError("分片清单损坏")
        for prefix, meta in shards.items():
            if (not re.fullmatch(r"[a-f0-9]{2}", prefix) or not isinstance(meta, dict)
                    or not isinstance(meta.get("digest"), str)
                    or not re.fullmatch(r"[a-f0-9]{64}", meta["digest"])
                    or type(meta.get("count")) is not int or not 0 < meta["count"] <= SHARD_LIMIT // 20):
                raise ValueError("分片字段损坏")
        self.directory = directory
        self.shards = shards
        self.cache = OrderedDict()

    def _load(self, prefix):
        meta = self.shards.get(prefix)
        if not meta:
            return {}
        if prefix in self.cache:
            self.cache.move_to_end(prefix)
            return self.cache[prefix]
        # 只从已校验的十六进制字段生成路径。某片损坏时丢弃该片，其他片仍可查询。
        digest = meta["digest"]
        try:
            raw = _bytes(self.directory / f"{prefix}-{digest}.json", SHARD_LIMIT)
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("分片摘要不匹配")
            entries = json.loads(raw)
            if (not isinstance(entries, dict) or len(entries) != meta["count"]
                    or not all(_SITE.fullmatch(k) and k.startswith(prefix) for k in entries)):
                raise ValueError("分片记录不匹配")
        except (OSError, ValueError, RuntimeError):
            entries = {}
        self.cache[prefix] = entries
        if len(self.cache) > 4:
            self.cache.popitem(last=False)
        return entries

    def __getitem__(self, site):
        if not isinstance(site, str) or not _SITE.fullmatch(site):
            raise KeyError(site)
        return self._load(site[:2])[site]

    def __iter__(self):
        for prefix in self.shards:
            yield from self._load(prefix)

    def __len__(self):
        return sum(meta["count"] for meta in self.shards.values())


def read(root, build):
    """保留裸索引和 v2 读取能力。v3 清单本身不能提供精确位置，必须取到校验过的分片。"""
    if not valid_id(build):
        return {}
    path = root / "sources" / (build + ".json")
    try:
        index = json.loads(_bytes(path, INLINE_LIMIT))
        if not isinstance(index, dict):
            return {}
        if index.get("version") == 3:
            if type(index["version"]) is not int or index.get("build") != build:
                return {}
            return dict(version=3, sites=ShardedSites(path.with_suffix(""), index.get("shards")))
        return index
    except (OSError, ValueError, RuntimeError):
        return {}
