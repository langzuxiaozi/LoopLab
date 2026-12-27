"""真实 Xcode 集成验证。只对两个无依赖样例执行 unsigned 构建，不枚举或安装设备。"""
from pathlib import Path
import os
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "Tests/Shared Apps/Harbor Pair.xcodeproj"
NAMES = ("Harbor East", "Harbor West")


def verify():
    # 两个目标的输入都带有原生标识，确保两次交叉构建不改动磁盘上的源文件。
    originals = {p: p.read_bytes() for p in (PROJECT.parent / name / "App.swift" for name in NAMES)}
    # 路径和两个 Target 名均含空格，防止构建参数被 shell 重新拆词。
    args = [ROOT / "Tools/loop", "check-device-build", "--project", PROJECT,
            "--scheme", "Both Harbors"]
    (ROOT / ".build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / ".build", prefix="Multi App ") as folder:
        env = dict(os.environ, LOOPLAB_DATA=folder)
        first = subprocess.run(args, env=env, capture_output=True, text=True, timeout=200)
        if first.returncode == 0 or not all(name in first.stderr for name in NAMES):
            raise RuntimeError("缺少 Target 时没有正确列出两个候选应用：" + first.stderr)
        for selected in NAMES:
            path = subprocess.check_output(args + ["--target", selected], env=env, text=True, timeout=800)
            # Xcode 可能经 /tmp 返回产物，而 Python 的临时目录使用 /private/tmp。
            # 验证双方实际存在的物理路径，同时防止目录内的链接指向测试范围外。
            products = Path(path.strip()).resolve(strict=True).parent
            if not products.is_relative_to(Path(folder).resolve(strict=True)):
                raise RuntimeError("构建没有使用隔离目录")
            for name in NAMES:
                # 同时检查两份实际 App，不能用「另一份没生成」来证明没有错误链接。
                app = products / (name + ".app")
                symbols = []
                for binary in [app / name, *app.glob("*.dylib")]:
                    symbols.extend(subprocess.check_output(["nm","-jU",binary], text=True).splitlines())
                entries = symbols.count("_LoopLabStart")
                if "_main" not in symbols or entries != int(name == selected):
                    raise RuntimeError(f"选中 {selected} 时 {name} 的入口不符合预期")
                # 入口来自额外的链接对象，SwiftUI 标记来自临时编译视图，须分别验证。
                marker = any("__LL5Frame" in symbol or "__ll5ID" in symbol for symbol in symbols)
                if marker != (name == selected):
                    raise RuntimeError(f"选中 {selected} 时 {name} 的 SwiftUI 定位符号不符合预期")
                print(f"选中 {selected}，{name} 标注启动符号数 {entries}，SwiftUI 定位 {marker}")
            if any(p.read_bytes() != original for p, original in originals.items()):
                raise RuntimeError("开发构建意外改动了业务文件")


if __name__ == "__main__":
    verify()
