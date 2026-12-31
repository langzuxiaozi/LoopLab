"""用当前 Xcode 创建一台临时 iPhone，依次运行视口和创建锚点验证。"""
import argparse
import json
from pathlib import Path
import re
import signal
import subprocess
import sys
import uuid


HERE = Path(__file__).resolve().parent
SIMCTL = ["xcrun", "simctl"]


def version(value):
    return tuple(int(part) for part in value.split(".")[:2])


def select_device(inventory, sdk):
    # 运行时可能来自另一套 Xcode，按数字比较主次版本。优先使用从 iOS 17 就支持的标准机型。
    models = {d["identifier"]: d for d in inventory["devicetypes"]
              if d["identifier"].startswith("com.apple.CoreSimulator.SimDeviceType.iPhone-")
              and d.get("isAvailable", True)}
    runtimes = [r for r in inventory["runtimes"] if r.get("isAvailable")
                and re.fullmatch(r"com\.apple\.CoreSimulator\.SimRuntime\.iOS-\d+-\d+(?:-\d+)?", r["identifier"])
                and re.fullmatch(r"\d+\.\d+(?:\.\d+)?", r["version"])
                and "beta" not in r["name"].lower() and (17, 0) <= version(r["version"]) <= version(sdk)]
    for runtime in sorted(runtimes, key=lambda r: version(r["version"]), reverse=True):
        if "supportedDeviceTypes" in runtime:
            supported = {d["identifier"] for d in runtime["supportedDeviceTypes"]
                         if d.get("isAvailable", True)} & models.keys()
        else:
            # 部分 simctl 只在机型上提供支持的系统版本范围。
            os_version = version(runtime["version"])
            supported = {key for key, d in models.items()
                         if version(d["minRuntimeVersionString"]) <= os_version
                         <= version(d.get("maxRuntimeVersionString", "65535.255"))}
        if supported:
            model = min(supported, key=lambda key: (not key.endswith("iPhone-15"),
                                                    not key.split("iPhone-")[-1].isdigit(), key))
            return model, runtime["identifier"]
    raise RuntimeError(f"未找到当前 Xcode 可用的 iPhone，请检查 iOS 17.0 至 {sdk} 的模拟器运行时")


def inventory():
    return json.loads(subprocess.check_output([*SIMCTL, "list", "-j"], timeout=60))


def run_checks(udid):
    failures = []
    for script, timeout in [("verify_viewport.py", 600), ("verify_creation_simulator.py", 900)]:
        print(f"开始运行 {script}", flush=True)
        try:
            subprocess.run([sys.executable, "-B", "-u", HERE / script, "--simulator", udid],
                           check=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as error:
            print(f"{script} 失败，{error}", file=sys.stderr, flush=True)
            failures.append(script)
        else:
            print(f"{script} 通过", flush=True)
    if failures:
        raise RuntimeError("模拟器验证失败，" + "、".join(failures))


def verify():
    sdk = subprocess.check_output(["xcrun", "--sdk", "iphonesimulator", "--show-sdk-version"],
                                  text=True, timeout=30).strip()
    before = inventory()
    model, runtime = select_device(before, sdk)
    existing = {d["udid"].upper() for devices in before["devices"].values() for d in devices}
    name = "LoopLab-" + uuid.uuid4().hex

    def new_device(value):
        # 绝不把 booted、all、已有设备号或其他非 UDID 输出交给 simctl。
        return value.upper() not in existing and re.fullmatch(
            r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}", value)

    print(f"iOS SDK {sdk}，创建 {name}，{model}，{runtime}", flush=True)
    udid = None
    try:
        created = subprocess.check_output([*SIMCTL, "create", name, model, runtime], text=True, timeout=90).strip()
        if not new_device(created):
            raise RuntimeError("simctl create 未返回新的模拟器 UDID")
        udid = created
        print(f"启动临时模拟器 {udid}", flush=True)
        subprocess.run([*SIMCTL, "boot", udid], check=True, timeout=90)
        subprocess.run([*SIMCTL, "bootstatus", udid], check=True, timeout=240)
        run_checks(udid)
    finally:
        if udid:
            print(f"关闭并删除临时模拟器 {udid}", flush=True)
            try:
                subprocess.run([*SIMCTL, "shutdown", udid], check=True, timeout=60)
            finally:
                subprocess.run([*SIMCTL, "delete", udid], check=True, timeout=60)
        else:
            # create 超时或被中断时，设备可能已经创建。只有本次随机名称、机型和系统唯一匹配才清理。
            matches = [d["udid"] for d in inventory()["devices"].get(runtime, [])
                       if d["name"] == name and d.get("deviceTypeIdentifier") == model and new_device(d["udid"])]
            if len(matches) == 1:
                print(f"删除创建中断的临时模拟器 {matches[0]}", flush=True)
                subprocess.run([*SIMCTL, "delete", matches[0]], check=True, timeout=60)


def interrupted(signum, frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    signal.signal(signal.SIGTERM, interrupted)
    verify()
