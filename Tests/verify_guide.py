"""运行 python3 Tests/verify_guide.py，用本机 Swift 验证旅行指南的真实浏览地址。"""
from pathlib import Path
import subprocess
import tempfile


TESTS = Path(__file__).resolve().parent
JOURNAL = TESTS.parent / "Voyage/Voyage/JournalView.swift"


def verify():
    # 两个业务类型是文件私有的。按声明边界原样抽取，与断言放进同一临时 Swift 文件。
    # 如果类型迁移或重名，必须明确失败，避免继续测试已经过时的逻辑副本。
    source = JOURNAL.read_text(encoding="utf-8")
    names = ("private struct GuidePlace:", "private struct GuideVisit {", "private struct TravelGuide:")
    if any(source.count(name) != 1 for name in names):
        raise RuntimeError("无法唯一定位旅行指南的业务模型，请核对 JournalView.swift")
    start, visit, end = (source.index(name) for name in names)
    if not start < visit < end:
        raise RuntimeError("旅行指南的业务模型已移动，请重新确认测试边界")
    checks = (TESTS / "GuideChecks.swift").read_text(encoding="utf-8")

    # 仅为 macOS 编译纯业务逻辑，模块缓存和可执行文件在退出时一并清理。
    with tempfile.TemporaryDirectory(prefix="Voyage Guide ") as folder:
        work = Path(folder)
        program = work / "main.swift"
        program.write_text("import Foundation\n" + source[start:end] + "\n" + checks, encoding="utf-8")
        binary = work / "guide-checks"
        subprocess.run(["xcrun", "--sdk", "macosx", "swiftc", "-swift-version", "5",
                        "-warnings-as-errors", "-module-cache-path", work / "Modules",
                        program, "-o", binary], cwd=work, check=True, timeout=120)
        subprocess.run([binary], cwd=work, check=True, timeout=15)


if __name__ == "__main__":
    verify()
