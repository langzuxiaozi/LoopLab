"""用真实 SwiftParser 验证大规模分片和增量解析。仅模拟工程登记，不调用 Xcode 构建、设备或模型。"""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import common
import instrument
import source_locations
import target_scope


def verify(root):
    files = {}
    for number in range(500):
        name = Path(f"Sources/Feature/Module{number}/CardScreen{number}.swift")
        body = "".join(f"let title{i} = UILabel()\n" for i in range(100))
        files[name] = f"import UIKit\nclass Card{number} {{\n{body}}}"
        (root / name).parent.mkdir(parents=True)
        (root / name).write_text(files[name], encoding="utf-8")

    parsed = []

    def command(args, **kwargs):
        # Linux 可以直接运行工具链自带的 swiftc。只替代 xcrun 的定位功能，仍编译原解析器。
        if sys.platform == "linux" and args[0] == "xcrun":
            swiftc = shutil.which("swiftc")
            if not swiftc:
                raise RuntimeError("缺少 Swift 工具链")
            if args[1] == "--find":
                return swiftc
            args = [swiftc, *args[2:]]
        if "--report" in args:
            parsed.extend(json.loads(kwargs["stdin"]))
        return common.command(args, **kwargs)

    def build():
        install = common.identifier()
        with patch.object(target_scope, "scoped_sources", return_value=files), \
             patch.object(instrument, "command", side_effect=command), \
             patch.dict(os.environ, LOOPLAB_SWIFT_UIKIT_CREATION="1", LOOPLAB_OBJC_AST_ARGUMENTS=""):
            instrument.swift_flags(dict(sourceRoot=str(root), project=str(root.parent)),
                                   dict(LOOPLAB_SCOPE="App"), root, install)
        index = source_locations.installation_index(root, install)
        if index.get("version") != 3:
            raise RuntimeError("未生成大工程索引，请检查 SwiftParser 和当前工具链")
        sites = set()
        for site, record in index["sites"].items():
            if source_locations.verified_site(index, site, record["parts"][0]) != record:
                raise RuntimeError("创建锚点没有通过分片验证")
            sites.add(site)
        if len(sites) != 50000:
            raise RuntimeError(f"应读回 50000 条记录，实际 {len(sites)}")
        return sites

    before = build()
    if len(parsed) != 500:
        raise RuntimeError("首次解析输入数量不符")
    parsed.clear()
    changed = next(iter(files))
    files[changed] = "// 新的注释\n" + files[changed]
    (root / changed).write_text(files[changed], encoding="utf-8")
    after = build()
    if parsed != [files[changed]] or len(before & after) != 49900:
        raise RuntimeError("增量解析范围或安装索引不符")
    print("两次各读回 50000 个创建点，第二次只重解析改动的文件，49900 个 site 保持一致。")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        verify(Path(work).resolve() / "App")
