"""仅替换进程调用，验证模拟器选择、测试命令与清理边界，不访问本机设备。"""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

if __package__:
    from . import run_simulator as runner
else:
    import run_simulator as runner


MODEL = "com.apple.CoreSimulator.SimDeviceType.iPhone-15"
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-18-2"
OLD = "DEADF00D-0000-0000-0000-000000000001"
NEW = "DEADF00D-0000-0000-0000-000000000002"


def runtime(version, model=MODEL):
    return dict(name="iOS " + version, isAvailable=True, version=version,
                identifier="com.apple.CoreSimulator.SimRuntime.iOS-" + version.replace(".", "-"),
                supportedDeviceTypes=[dict(identifier=model)])


class SimulatorRunner(unittest.TestCase):
    def setUp(self):
        self.data = dict(devicetypes=[dict(identifier=MODEL)], runtimes=[runtime("18.2")],
                         devices={RUNTIME: [dict(name="用户设备", udid=OLD, state="Booted")]})
        self.calls = []
        self.errors = {}
        self.created = NEW

    def test_select_latest_compatible_stable_runtime(self):
        ipad = "com.apple.CoreSimulator.SimDeviceType.iPad-Pro"
        pro = MODEL + "-Pro"
        self.data["devicetypes"].extend([dict(identifier=ipad), dict(identifier=pro)])
        self.data["runtimes"][0]["supportedDeviceTypes"].insert(0, dict(identifier=pro))
        self.data["runtimes"] += [runtime("17.5"), runtime("18.10"), runtime("26.0"),
                                  dict(runtime("18.3"), isAvailable=False),
                                  dict(runtime("18.4"), name="iOS 18.4 beta"), runtime("18.5", ipad)]
        self.assertEqual(runner.select_device(self.data, "18.5"), (MODEL, RUNTIME))
        self.assertEqual(runner.select_device(self.data, "17.5")[1], runtime("17.5")["identifier"])
        self.data["devicetypes"][0]["isAvailable"] = False
        self.assertEqual(runner.select_device(self.data, "18.5"), (pro, RUNTIME))

    def test_device_version_bounds_without_runtime_model_list(self):
        del self.data["runtimes"][0]["supportedDeviceTypes"]
        self.data["devicetypes"][0].update(minRuntimeVersionString="17.0.0", maxRuntimeVersionString="18.2.0")
        self.assertEqual(runner.select_device(self.data, "18.2"), (MODEL, RUNTIME))
        self.data["devicetypes"][0]["maxRuntimeVersionString"] = "18.1.0"
        with self.assertRaises(RuntimeError):
            runner.select_device(self.data, "18.2")

    def output(self, args, **kwargs):
        self.assertGreater(kwargs["timeout"], 0)
        if args == ["xcrun", "--sdk", "iphonesimulator", "--show-sdk-version"]:
            return "18.2\n"
        if args == ["xcrun", "simctl", "list", "-j"]:
            return json.dumps(self.data)
        self.assertEqual(args[:3], ["xcrun", "simctl", "create"])
        self.assertRegex(args[3], r"^LoopLab-[0-9a-f]{32}$")
        self.assertEqual(args[4:], [MODEL, RUNTIME])
        self.calls.append("create")
        if "create" in self.errors:
            self.data["devices"][RUNTIME].append(dict(name=args[3], deviceTypeIdentifier=MODEL, udid=NEW))
            raise self.errors["create"]
        return self.created

    def run_command(self, args, *, check, timeout):
        self.assertTrue(check)
        self.assertGreater(timeout, 0)
        if args[0] == sys.executable:
            step = args[3].name
            self.assertEqual(args, [sys.executable, "-B", "-u", Path(__file__).resolve().with_name(step),
                                    "--simulator", NEW])
        else:
            step = args[2]
            self.assertEqual(args, ["xcrun", "simctl", step, NEW])
        self.calls.append(step)
        if step in self.errors:
            raise self.errors[step]

    def verify(self):
        with patch.object(subprocess, "check_output", self.output), patch.object(subprocess, "run", self.run_command), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            runner.verify()

    def test_run_both_with_explicit_new_udid(self):
        self.verify()
        self.assertEqual(self.calls, ["create", "boot", "bootstatus", "verify_viewport.py",
                                      "verify_creation_simulator.py", "shutdown", "delete"])

    def test_no_runtime_no_mutations(self):
        self.data["runtimes"] = [runtime("16.4")]
        with self.assertRaises(RuntimeError):
            self.verify()
        self.assertEqual(self.calls, [])

    def test_reject_aliases_and_existing_udid(self):
        for value in ("booted", "all", OLD.lower(), NEW + "\n" + OLD):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                self.created = value
                self.calls.clear()
                self.verify()
            self.assertEqual(self.calls, ["create"])

    def test_interrupted_create_cleans_only_new_matching_device(self):
        self.errors["create"] = subprocess.TimeoutExpired("create", 90)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.verify()
        self.assertEqual(self.calls, ["create", "delete"])

    def test_boot_timeout_still_cleans_up(self):
        self.errors["bootstatus"] = subprocess.TimeoutExpired("bootstatus", 240)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.verify()
        self.assertEqual(self.calls, ["create", "boot", "bootstatus", "shutdown", "delete"])

    def test_either_suite_fails_run_both_and_cleanup(self):
        for script, error in (("verify_viewport.py", subprocess.TimeoutExpired("viewport", 600)),
                              ("verify_creation_simulator.py", subprocess.CalledProcessError(1, "creation"))):
            with self.subTest(script=script), self.assertRaisesRegex(RuntimeError, script):
                self.calls.clear()
                self.errors = {script: error}
                self.verify()
            self.assertEqual(self.calls[-4:], ["verify_viewport.py", "verify_creation_simulator.py",
                                               "shutdown", "delete"])

    def test_delete_even_if_shutdown_fails(self):
        self.errors["shutdown"] = subprocess.CalledProcessError(1, "shutdown")
        with self.assertRaises(subprocess.CalledProcessError):
            self.verify()
        self.assertEqual(self.calls[-2:], ["shutdown", "delete"])
