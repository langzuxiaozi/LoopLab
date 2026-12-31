"""只缓存 SwiftSyntax 的逐文件输出。site、安装索引和编译器输入仍由本轮原文生成。"""
import hashlib
import json
import re

from common import Problem, save_bytes

# 256 个目录分别限量，不必为每一批源码遍历整棵缓存目录。单条超过预算则仅在内存中使用。
BUCKET_BYTES = 256 << 10
BUCKET_FILES = 32


def _load(path, key):
    try:
        if path.resolve() != path or not path.is_file() or path.stat().st_size > BUCKET_BYTES:
            return None
        with path.open("rb") as stream:
            data = stream.read(BUCKET_BYTES + 1)
        checksum, _, payload = data.partition(b"\n")
        # 摘要包括输入键。同长度误写、错放其他文件的合法缓存也必须重新解析。
        if len(data) > BUCKET_BYTES or checksum != hashlib.sha256(key.encode() + payload).hexdigest().encode():
            return None
        return json.loads(payload)
    except (OSError, ValueError, RuntimeError):
        return None


def _store(path, key, result):
    raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
    data = hashlib.sha256(key.encode() + raw).hexdigest().encode() + b"\n" + raw
    try:
        if len(data) > BUCKET_BYTES or path.resolve() != path:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = []
        for sibling in path.parent.iterdir():
            if (sibling != path and re.fullmatch(r"[a-f0-9]{64}\.cache", sibling.name)
                    and not sibling.is_symlink() and sibling.is_file()):
                info = sibling.stat()
                existing.append((info.st_mtime_ns, info.st_size, sibling))
        remaining = BUCKET_BYTES - len(data)
        for i, (_, size, sibling) in enumerate(sorted(existing, reverse=True)):
            if i >= BUCKET_FILES - 1 or size > remaining:
                sibling.unlink(missing_ok=True)
            else:
                remaining -= size
        save_bytes(path, data)
    except (OSError, RuntimeError, Problem):
        # 缓存只是加速层。磁盘只读、清理竞争均不应使一次有效的语法解析失败。
        return


def parse(root, fingerprint, texts, uikit, analyze):
    # SwiftParser 每份源码单独建树，不依赖文件路径或同批其他文件。因而相同字节可共用解析，
    # 但后续 transform 仍按各自路径重算结构键，不能直接复用别的文件的安装记录。
    prefix = f"1:{fingerprint}:{int(uikit)}:".encode()
    keys = [hashlib.sha256(prefix + text.encode()).hexdigest() for text in texts]
    unique = dict(zip(keys, texts))
    paths = {key: root / "swift-parsed" / key[:2] / (key + ".cache") for key in unique}
    rows = {key: _load(path, key) for key, path in paths.items()}
    missing = [key for key, row in rows.items() if row is None]
    if missing:
        fresh = analyze([unique[key] for key in missing])
        if (not isinstance(fresh, list) or len(fresh) != len(missing)
                or not all(isinstance(row, dict) and isinstance(row.get("sites"), list)
                           and isinstance(row.get("skipped"), dict) for row in fresh)):
            raise Problem("Swift 解析结果不完整，拒绝错配定位")
        for key, row in zip(missing, fresh):
            rows[key] = row
            _store(paths[key], key, row)
    # 重新按原始输入顺序展开，空结果、诊断和重复内容都要占自己的位置。
    return [rows[key] for key in keys]
