"""同一 Xcode 构建目录内升级定位规则。只使用隔离练习工程和未签名 iPhoneOS 产物。"""
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Tools"))
import common
import instrument
from target import compile_overlay


def verify():
    # 以已验收工程的副本连续构建，测试期间不更改业务源码，也不碰已签名的构建目录。
    (ROOT / ".build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="Incremental ", dir=ROOT / ".build") as folder:
        work = Path(folder).resolve()
        project = work / "Voyage"
        shutil.copytree(ROOT / "Voyage", project, ignore=shutil.ignore_patterns("xcuserdata", ".build"))
        cfg = dict(project=str(project), container=str(project / "Voyage.xcworkspace"),
                   platform="device", device="", team="", scheme="Voyage", target="Voyage",
                   sourceRoot=str(project / "Voyage"), bundle="dev.looplab.sample.voyage")
        cache = work / "Build"
        source = project / "Voyage/JournalView.swift"
        original = source.read_bytes()
        parse = instrument.parse

        def old_sites(root, texts):
            # 唯一的测试替身是旧版语法规则。仍用真实 SwiftParser 解析，旧规则只报告显式 ID。
            return [[r for r in file if "constructor" not in r] for file in parse(root, texts)]

        def build():
            version = common.identifier()
            app = compile_overlay(cfg, cache, version, "Voyage.app", unsigned=True)
            index = common.read(cache / "sources" / (version + ".json"))["sites"]
            if source.read_bytes() != original:
                raise RuntimeError("构建期间原始业务源码发生变化")
            # Swift 的调试代码可能位于单独的 debug.dylib。仅检查入口符号或索引不能发现旧对象。
            payload = b"".join(p.read_bytes() for p in (app / "Voyage", app / "Voyage.debug.dylib")
                               if p.is_file())
            if not index or not all((k + str(v["line"])).encode() in payload for k, v in index.items()):
                raise RuntimeError("最终产物未包含本轮所有源码位置，请核对 Swift 增量编译")
            keys = [v["parts"][0] for v in index.values() if v.get("constructor") == "Text"]
            if any(key.encode() not in payload for key in keys):
                raise RuntimeError("位置与产物中的无标识标题不一致")
            return len(index), len(keys)

        with patch.object(instrument, "parse", side_effect=old_sites):
            old = build()
        current, repeated = build(), build()
        if old[1] or not current[1] or current != repeated:
            raise RuntimeError("旧规则、升级和重复构建的 Text 数量不符合预期")
        print("隔离增量编译通过，位置总数与 Text 数量", old, "→", current, "→", repeated)


if __name__ == "__main__":
    verify()
