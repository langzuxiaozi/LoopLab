"""真实的千文件混编编译。只生成临时 Xcode 工程，不登记工作台、不连接手机、不办理签名。"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Tools"))
import agent


# xcodeproj 仅用于生成临时夹具。产品接入和业务工程都不依赖 Ruby。
PROJECT = """
require 'xcodeproj'
project = Xcodeproj::Project.open('Bookshelf.xcodeproj')
app = project.targets.find { |t| t.name == 'Bookshelf' }
group = project.main_group['Bookshelf'].new_group('Scale', 'Scale')
Dir.glob('Bookshelf/Scale/*').sort.each do |path|
  ref = group.new_file(File.basename(path))
  app.source_build_phase.add_file_reference(ref) unless path.end_with?('.h')
end
project.save
"""


def verify():
    (ROOT / ".build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / ".build", prefix="Large mixed ") as temp:
        folder = Path(temp).resolve()
        workspace = folder / "Sample"
        shutil.copytree(ROOT / "Bookshelf", workspace, ignore=shutil.ignore_patterns("xcuserdata", ".build"))
        source = workspace / "Bookshelf"
        scale = source / "Scale"
        scale.mkdir()
        # 每个实现独立加入 Compile Sources，头文件由实现真实引用。填充注释只用于跨越原有字节门槛。
        padding = "//" + "x" * 16384 + "\n"
        for i in range(350):
            (scale / f"F{i}.h").write_text(padding + f"int leaf{i}(void);\n")
            (scale / f"F{i}.m").write_text(padding + f'#import "F{i}.h"\nint leaf{i}(void) {{ return {i}; }}\n')
            (scale / f"Unit{i}.swift").write_text(padding + f"enum Unit{i} {{ static let number = {i} }}\n")
        subprocess.run(["ruby", "-e", PROJECT], cwd=workspace, check=True, timeout=45)
        tracemalloc.start()
        files = agent.sources(source, mixed=True)
        hashes = {path: hashlib.sha256(text.encode()).digest() for path, text in files.items()}
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        total = sum((source / path).stat().st_size for path in hashes)
        assert len(hashes) == 1055 and total > 16 << 20 and peak < total
        print(f"业务文件 {len(hashes)}，字节 {total}，枚举与摘要 Python 分配峰值 {peak}", flush=True)
        env = dict(os.environ, LOOPLAB_DATA=str(folder / "sandbox"), PYTHONDONTWRITEBYTECODE="1")
        cmd = [ROOT / "Tools/loop", "check-device-build", "--project", workspace / "Bookshelf.xcworkspace",
               "--scheme", "Bookshelf", "--target", "Bookshelf", "--source-root", "Bookshelf"]
        app = Path(subprocess.check_output(cmd, text=True, env=env, timeout=600).strip())
        assert app.resolve().is_relative_to(folder)
        binaries = [app / "Bookshelf", *app.glob("*.dylib")]
        symbols = set()
        for binary in binaries:
            symbols.update(subprocess.check_output(["nm", "-jU", binary], text=True).splitlines())
        assert {"_LoopLabStart", "_leaf349", "_PrintFolio", "_OBJC_CLASS_$_ReadingController"} <= symbols
        assert any("Unit349" in sym for sym in symbols)
        assert not any("LoopTrail" in sym for sym in symbols), "未登记的副本不能编入诊断"
        for name in ("libPrintKit.a", "SeaCatalog.o"):
            assert b"LoopLabStart" not in (app.parent / name).read_bytes()
        assert all(hashlib.sha256((source / path).read_bytes()).digest() == digest for path, digest in hashes.items())
        print("混编产物、临时组件和依赖隔离已核对，全部源文件摘要未变。")


if __name__ == "__main__":
    verify()
