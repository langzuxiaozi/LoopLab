"""独立 UIKit 视口、选区与复拍验证。仅使用显式指定的已启动 iOS 模拟器，不读取已有应用数据。"""
import argparse
import json
from pathlib import Path
import plistlib
import subprocess
import tempfile
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]


def command(*args, timeout=30):
    return subprocess.check_output(args, text=True, timeout=timeout).strip()


def build(folder, identifier):
    app = folder / "ViewportChecks.app"
    app.mkdir()
    # 直接链接生产视口、截图、收件箱和手机存储代码。独立临时应用不链接传输层。
    sdk = command("xcrun", "--sdk", "iphonesimulator", "--show-sdk-path")
    # 以最低支持的宿主部署版本编译真实截图代码。即使运行在较新模拟器上，
    # 也能在编译阶段发现 automationElements 等新 API 缺少可用性检查的问题。
    deployment = "15.0"
    # 新模拟器首次启动时，系统服务与 swiftc 争用内存。整模块只启动一次 Swift 前端，
    # 避免每个主文件各自解析其余源码。保留 Debug 检查，并为 SDK 冷缓存留出时间。
    command("xcrun", "--sdk", "iphonesimulator", "swiftc", "-sdk", sdk, "-target", f"arm64-apple-ios{deployment}-simulator",
            "-module-cache-path", folder / "Modules", "-swift-version", "5", "-warnings-as-errors",
            "-whole-module-optimization", "-Onone",
            "-DDEBUG", "-DLOOPLAB_NAVIGATION", "-import-objc-header", ROOT / "Tools/Navigation.h",
            "-parse-as-library", ROOT / "Shared/Wire.swift", ROOT / "Overlay/Viewport.swift", ROOT / "Overlay/Navigation.swift",
            ROOT / "Overlay/Capture.swift", ROOT / "Overlay/Editor.swift", ROOT / "Overlay/Inbox.swift",
            ROOT / "Overlay/Store.swift", ROOT / "Tests/ViewportChecks.swift",
            "-o", app / "ViewportChecks", timeout=300)
    info = dict(CFBundleIdentifier=identifier, CFBundleName="ViewportChecks", CFBundleExecutable="ViewportChecks",
                CFBundlePackageType="APPL", CFBundleVersion="1", CFBundleShortVersionString="1.0",
                MinimumOSVersion=deployment, CFBundleSupportedPlatforms=["iPhoneSimulator"], UIDeviceFamily=[1, 2],
                UILaunchScreen={}, UIApplicationSceneManifest=dict(UIApplicationSupportsMultipleScenes=False))
    (app / "Info.plist").write_bytes(plistlib.dumps(info))
    command("codesign", "--sign", "-", app)
    command("codesign", "--verify", "--strict", app)
    return app


def run(sim, identifier, app):
    # 每次使用全新的测试包标识，并排除碰撞。清理范围严格限定为本次安装成功的临时包。
    devices = json.loads(command("xcrun", "simctl", "list", "devices", "booted", "--json"))["devices"]
    if not any(row["udid"] == sim and row["state"] == "Booted" for key, rows in devices.items()
               if ".iOS-" in key for row in rows):
        raise RuntimeError("必须指定已开机的 iOS 模拟器")
    if subprocess.run(["xcrun", "simctl", "get_app_container", sim, identifier], timeout=20,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("临时测试包标识冲突")
    command("xcrun", "simctl", "install", sim, app, timeout=90)
    try:
        data = Path(command("xcrun", "simctl", "get_app_container", sim, identifier, "data"))
        command("xcrun", "simctl", "launch", sim, identifier)
        result = data / "Library/Caches/viewport.json"
        # 新建模拟器首次启动应用还要完成多轮异步布局，每轮 settle 最多等待 2.4 秒。
        deadline = time.monotonic() + 75
        while not result.exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        if not result.is_file():
            raise RuntimeError("测试场景未能提交结果")
        evidence = json.loads(result.read_bytes())
        for check in evidence["passed"]:
            print("通过", check)
        # 原有 34 项位置与身份验证，8 项重复实例、8 项重排、5 项收件箱复拍和 11 项导航验证。
        if evidence["failure"] or len(evidence["passed"]) != 66:
            raise RuntimeError(evidence["failure"] or "验证项目数不符")
        print("视口验证 66 项通过", flush=True)
    finally:
        command("xcrun", "simctl", "uninstall", sim, identifier)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build-only", action="store_true", help="只编译签名，不访问模拟器")
    mode.add_argument("--simulator", help="指定已启动的专用 iOS 模拟器 UDID")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Viewport Checks ") as tmp:
        bundle = "dev.looplab.test.viewport" + uuid.uuid4().hex
        application = build(Path(tmp), bundle)
        print("视口测试包编译、签名验证通过")
        if args.simulator:
            run(args.simulator, bundle, application)
