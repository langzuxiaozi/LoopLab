"""在临时目录编译实际手机与工作台共用的展示模型，无需运行 UI 或连接设备。"""
from pathlib import Path
import subprocess
import tempfile


def verify():
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="LoopLab Batch UI ") as folder:
        # 避免沿用工作台应用的缓存或在其目录写入可执行文件。
        binary = Path(folder) / "BatchChecks"
        subprocess.run(["xcrun", "--sdk", "macosx", "swiftc", "-swift-version", "5",
                        "-parse-as-library", "-warnings-as-errors", "-module-cache-path",
                        Path(folder) / "Modules", project / "Shared/Wire.swift",
                        project / "Mac/LoopClient.swift", project / "Tests/BatchPresentationChecks.swift",
                        "-o", binary], check=True, timeout=120)
        subprocess.run([binary], check=True, timeout=15)


if __name__ == "__main__":
    verify()
