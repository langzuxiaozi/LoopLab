"""仅在 Linux 测试时定位编译器，保留真实 SwiftParser 编译和运行过程。"""
import shutil
import sys
import common


def run(args, **kwargs):
    if sys.platform == "linux" and args[0] == "xcrun":
        swiftc = shutil.which("swiftc")
        if not swiftc:
            raise RuntimeError("缺少 Swift 工具链")
        if args[1:] == ["--find", "swiftc"]:
            return swiftc
        if args[1] == "swiftc":
            args = [swiftc, *args[2:]]
    return common.command(args, **kwargs)
