"""CI 的全量测试入口。普通开发环境仍可用 unittest 在没有 libclang 时运行其他用例。"""
from pathlib import Path
import sys
import unittest

from clang import cindex


class CIResult(unittest.TextTestResult):
    # 统计实际成功的测试。unittest 的 testsRun 也包含跳过项，不能证明 AST 已经跑过。
    objc_passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        if test.id().startswith("test_objc_creation."):
            self.objc_passed += 1


def main():
    # 固定使用同一个 wheel 内的绑定和库，避免误加载 Xcode 或系统中另一版本的 libclang。
    name = "libclang.dylib" if sys.platform == "darwin" else "libclang.so"
    library = (Path(cindex.__file__).parent / "native" / name).resolve(strict=True)
    cindex.Config.set_library_file(str(library))
    cindex.Index.create()
    print(f"libclang loaded: {library}", flush=True)

    suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent))
    result = unittest.TextTestRunner(verbosity=2, resultclass=CIResult).run(suite)
    skipped = sum(test.id().startswith("test_objc_creation.") for test, _ in result.skipped)
    print(f"Objective-C AST: {result.objc_passed} passed, {skipped} skipped")
    # 防止测试文件被移出发现范围时以零项成功退出。新增用例不受此下限约束。
    if result.objc_passed < 14 or skipped:
        raise SystemExit("OC AST 必须至少通过 14 项且无跳过，请检查测试发现和 libclang 依赖")
    if not result.wasSuccessful():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
