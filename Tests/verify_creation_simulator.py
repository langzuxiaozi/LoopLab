"""两次安装同一个 UIKit 示例，在真实模拟器中验证无业务 ID 的创建定位和逐项复拍。"""
import argparse
import json
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "Tools"))
from verify_viewport import command

# 从业务原文独立计算预期行列，不让索引自己证明自己。
SAMPLES = {"objc": (Path("OCLabel.m"), "price", "OC"),
           "swift": (Path("SwiftLabel.swift"), "title", "Swift")}
TRIPLE = "arm64-apple-ios17.0-simulator"


def sources(folder, version):
    result = {}
    for path, _, _ in SAMPLES.values():
        text = (HERE / "Fixtures/Creation" / path).read_text()
        if version == 2:
            text = "// 第二次安装，创建声明下移一行。\n" + text.replace(" v1", " v2")
        (folder / path).write_text(text)
        result[path] = text
    return result


def map_sources(folder, root, build, files, arguments):
    import common
    import instrument
    # 此独立测试包直接编译两份已知输入，不扫描工作区或借用用户的工程登记。
    # 用生产构建器生成 VFS、宏头和按安装号隔离的索引，两个编译器仍以原文件为输入。
    manifest = root / "arguments.json"
    common.save(manifest, {"OCLabel.m": arguments})
    os.environ.update(LOOPLAB_OBJC_AST_ARGUMENTS=str(manifest), LOOPLAB_SWIFT_UIKIT_CREATION="1")
    entries = {}
    try:
        flags = instrument._build_flags(folder, {"LOOPLAB_SCOPE": "Creation"}, root, build, files, entries, None)
    except common.Problem as error:
        if "OC AST 缺少正确的编译上下文" in str(error):
            # 生产路径不输出用户源码。此处仅对仓库自带的样例打印 SDK 解析错误。
            from clang import cindex
            unit = cindex.Index.create().parse(str(folder / "OCLabel.m"), args=arguments)
            for diagnostic in unit.diagnostics:
                if diagnostic.severity >= cindex.Diagnostic.Error:
                    print(diagnostic, file=sys.stderr)
        raise
    if len(entries) != 2 or {e["file"] for e in entries.values()} != {str(p) for p in files}:
        raise RuntimeError(f"创建映射未覆盖两个宿主文件，实际为 {entries}")
    return {flag.partition("=")[0]: shlex.split(flag.partition("=")[2])
            for flag in flags if flag.startswith("LL_")}


def compile_app(work, device, build, original, version):
    folder = work / "Sample"
    files = sources(folder, version)
    sdk = command("xcrun", "--sdk", "iphonesimulator", "--show-sdk-path")
    resource = command("xcrun", "--sdk", "iphonesimulator", "clang", "-print-resource-dir")
    # Python wheel 中没有 Xcode 的内置头文件。解析器与实际编译器共用 SDK、架构和头文件目录。
    args = ["-x", "objective-c", "-target", TRIPLE, "-isysroot", sdk, "-isystem", resource + "/include",
            "-I", str(folder), "-fobjc-arc", "-fblocks", "-fno-modules"]
    flags = map_sources(folder, device.root, build, files, args)
    app = work / f"v{version}" / "CreationChecks.app"
    app.mkdir(parents=True)
    objc, swift = app.parent / "OCLabel.o", app.parent / "SwiftLabel.o"
    command("xcrun", "--sdk", "iphonesimulator", "clang", *args, *flags["LL_CLANG_Creation"],
            "-c", folder / "OCLabel.m", "-o", objc, timeout=100)
    compiler = ["xcrun", "--sdk", "iphonesimulator", "swiftc", "-sdk", sdk, "-target", TRIPLE,
                "-swift-version", "5", "-parse-as-library", "-warnings-as-errors",
                "-module-cache-path", work / "Modules"]
    command(*compiler, "-module-name", "CreationSample", *flags["LL_SWIFT_Creation"],
            "-emit-object", folder / "SwiftLabel.swift", "-o", swift, timeout=120)
    if any((folder / path).read_text() != text for path, text in files.items()):
        raise RuntimeError("映射或编译改动了业务原文")

    # 每次安装生成自己的常量。覆盖安装必须能读旧票据，但不能复用旧安装的 site。
    constants = app.parent / "LoopBuild.swift"
    constants.write_text(f'''enum LoopBuild {{
    static let id = "{build}"
    static let original = "{original}"
    static let trustedInstalls: Set<String> = [original, id]
    static let browseArgument: String? = nil
    static let browseKey: String? = nil
}}
''')
    modules = ["Viewport", "Navigation", "Capture", "Editor", "Inbox", "Store", "ObjCAnchor", "Transfer"]
    command(*compiler, "-whole-module-optimization", "-Onone",
            "-DDEBUG", "-DLOOPLAB_TARGET_SCOPE", "-module-name", "CreationChecks",
            "-import-objc-header", folder / "OCLabel.h", ROOT / "Shared/Wire.swift", constants,
            *(ROOT / "Overlay" / (name + ".swift") for name in modules),
            HERE / "CreationChecks.swift", objc, swift, "-o", app / "CreationChecks", timeout=300)
    info = dict(CFBundleIdentifier=device.bundle, CFBundleExecutable="CreationChecks", CFBundleName="CreationChecks",
                CFBundlePackageType="APPL", CFBundleVersion=str(version), CFBundleShortVersionString=f"{version}.0",
                MinimumOSVersion="17.0", CFBundleSupportedPlatforms=["iPhoneSimulator"], UIDeviceFamily=[1, 2],
                UILaunchScreen={}, UIApplicationSceneManifest=dict(UIApplicationSupportsMultipleScenes=False))
    (app / "Info.plist").write_bytes(plistlib.dumps(info))
    command("codesign", "--sign", "-", app)
    command("codesign", "--verify", "--strict", app)
    return app, files


def wait_for_checks(device, build, version):
    data = command("xcrun", "simctl", "get_app_container", device.udid, device.bundle, "data")
    result = Path(data) / "Library/Caches" / f"creation-{build}.json"
    deadline = time.monotonic() + 60
    while not result.exists() and time.monotonic() < deadline:
        time.sleep(0.25)
    if not result.is_file():
        raise RuntimeError(f"模拟器未回传本次安装的测试结果 {build}")
    evidence = json.loads(result.read_bytes())
    for check in evidence["passed"]:
        print("通过", check, flush=True)
    expected = {1: 9, 2: 12}[version]
    if evidence["build"] != build or len(evidence["passed"]) != expected or evidence["failure"]:
        raise RuntimeError(evidence["failure"] or "模拟器验证项目数或安装号不符")
    print(f"创建定位 v{version} 应用内验证 {expected} 项通过", flush=True)


def check_location(root, ticket, files):
    import source_locations
    path, token, _ = SAMPLES[ticket["note"]]
    raw = files[path].encode()
    offset = raw.index(token.encode() + b" = ")
    line, column = raw.count(b"\n", 0, offset) + 1, offset - raw.rfind(b"\n", 0, offset)
    hits = source_locations.locate(root, [ticket], files)[ticket["id"]]
    expected = dict(elementIndex=0, kind="exact", match="creation", file=str(path), line=line, column=column)
    if [hit for hit in hits if hit["elementIndex"] == 0] != [expected]:
        raise RuntimeError(f"无 ID 控件定位错误，期望 {expected}，实际 {hits}")
    print(f"{ticket['note']} 创建位置 {path}:{line}:{column}", flush=True)


def check_results(queue, build, files, version):
    import common
    import source_locations
    import workflow
    # Queue.sync 通过 simctl 读取实际应用容器，核验 ready.txt、附件、安装索引和两份复拍证明。
    queue.sync()
    device = queue.target
    if common.read(device.root / "installed.json")["id"] != build:
        raise RuntimeError("缺少本轮应用启动回执")
    if len(queue.rows) != 2 or {row["ticket"]["note"] for row in queue.rows.values()} != set(SAMPLES):
        raise RuntimeError("未收到 OC 和 Swift 两张独立标注")
    for uid, row in queue.rows.items():
        ticket = row["ticket"]
        primary = ticket["elements"][0]
        lang = ticket["note"]
        _, _, label = SAMPLES[lang]
        if (primary["identityKind"] != "creation" or primary["framework"] != "uikit" or primary["ambiguous"]
                or not primary["identifier"].startswith("ll" + lang + ".") or primary["label"] != label + " v1"):
            raise RuntimeError(f"{lang} 主控件未保留唯一的创建身份")
        if version == 1:
            if ticket["installID"] != build or row["report"]["state"] != "sent":
                raise RuntimeError(f"{lang} 标注未由本轮应用提交")
            check_location(device.root, ticket, files)
            continue

        # 新图需有独立的人工确认及双版本索引证明。只进入 review，不能代替用户接受。
        matched = row.get("matched", {})
        if (row["report"]["state"] != "review" or matched.get("manual") is not True
                or matched.get("installID") != build or matched.get("identifier") != primary["identifier"]
                or matched.get("site") == primary["site"] or not matched.get("site")
                or (device.local / f"{uid}.1.decision.json").exists()):
            raise RuntimeError(f"{lang} 无有效手动复拍证明或误触发了验收，实际为 {matched}")
        if workflow.confirm_frame(device, dict(ticket=ticket), dict(number=1, installID=ticket["installID"])):
            raise RuntimeError(f"{lang} 新版证明被误用于旧安装")
        before = (device.local / f"{uid}.base.png").read_bytes()
        after = (device.local / f"{uid}.1.after.png").read_bytes()
        if before == after or not all(png.startswith(b"\x89PNG\r\n\x1a\n") for png in (before, after)):
            raise RuntimeError(f"{lang} 复拍未产生新的 PNG")
        if any(hit["kind"] == "exact" for hit in source_locations.locate(device.root, [ticket], files)[uid]):
            raise RuntimeError(f"{lang} 旧票据误命中新源码")
        # 用新帧真实命中的 site 和键查新版本源码。保留原始票据，绝不反写标注的安装号。
        current = dict(primary, identifier=matched["identifier"], site=matched["site"])
        check_location(device.root, dict(ticket, installID=build, elements=[current]), files)
        print(f"{lang} 跨安装复拍通过，创建键稳定，旧位置失效，复拍图与原图不同，等待验收", flush=True)


def verify(work, sim):
    import common
    import target
    import workflow
    devices = json.loads(command("xcrun", "simctl", "list", "devices", "booted", "--json"))["devices"]
    if not any(d["udid"] == sim and d["state"] == "Booted" for key, items in devices.items()
               if ".iOS-" in key and int(key.split(".iOS-")[1].split("-")[0]) >= 17 for d in items):
        raise RuntimeError("必须指定已启动的 iOS 17 或更高版本模拟器 UDID")
    bundle = "dev.looplab.test.creation" + uuid.uuid4().hex
    if subprocess.run(["xcrun", "simctl", "get_app_container", sim, bundle], timeout=20,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("临时包标识冲突")
    folder = work / "Sample"
    folder.mkdir()
    shutil.copyfile(HERE / "Fixtures/Creation/OCLabel.h", folder / "OCLabel.h")
    device = target.Target(dict(project=str(work), sourceRoot=str(folder), scheme="CreationChecks",
                                device=sim, platform="sim", bundle=bundle, team=""))
    queue = workflow.Queue(device)
    original = common.identifier()
    installed = False
    try:
        for version, build in enumerate((original, common.identifier()), start=1):
            print(f"构建创建定位模拟器样例 v{version}，安装号 {build}", flush=True)
            app, files = compile_app(work, device, build, original, version)
            common.save(device.root / "attempt.json", dict(id=build, bundle=bundle, target=sim, at=time.time()))
            command("xcrun", "simctl", "install", sim, app, timeout=90)
            installed = True
            if version == 2:
                # 使用固定的第二版改动替代模型回复，正常下发报告，手机必须找回首版票据和底图。
                for row in queue.rows.values():
                    report = row["report"]
                    report.update(state="waiting", message="请核对新版标签",
                                  rounds=[dict(number=1, request=row["ticket"]["note"], reply="已改为 v2",
                                               result="fixed", installID=build)])
                queue.flush(force=True)
            command("xcrun", "simctl", "launch", sim, bundle)
            wait_for_checks(device, build, version)
            check_results(queue, build, files, version)
            command("xcrun", "simctl", "terminate", sim, bundle)
    finally:
        if installed:
            command("xcrun", "simctl", "uninstall", sim, bundle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulator", required=True, help="指定已启动的专用 iOS 模拟器 UDID")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="LoopLab Creation ") as tmp:
        # 导入 common 前指定隔离目录，避免访问使用者已配置的工作台或启动任何监听。
        directory = Path(tmp).resolve()
        os.environ["LOOPLAB_DATA"] = str(directory / "Workbench")
        verify(directory, args.simulator)
