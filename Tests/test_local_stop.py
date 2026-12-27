"""两个独立 CLI 共用测试队列，核对持锁期间的停止请求。不接入 Xcode、真实设备或账号。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if __package__:
    from .test_pipeline import PNG
else:
    from test_pipeline import PNG
import common
import projects
import target


class StopProcessTests(unittest.TestCase):
    def test_stop_while_locked_delete_restore_and_no_resubmission(self):
        with tempfile.TemporaryDirectory(prefix="LoopLab-停止-") as directory:
            temp = Path(directory).resolve()
            home, project, phone = temp / "mac", temp / "source", temp / "phone"
            out = phone / target.CONTAINER / "out"
            out.mkdir(parents=True)
            project.mkdir()
            source = project / "App.swift"
            source.write_text("let original = 1")
            config = dict(project=str(project), scheme="Local", platform="sim", bundle="dev.test.stop",
                          device="FAKE", team="")
            common.save(home / "selection.json", config)
            with patch.object(common, "HOME", home):
                root = common.storage(config)
            uid, build = common.identifier(), common.identifier()
            common.save(root / "attempt.json", dict(id=build, target="FAKE", bundle=config["bundle"]))
            (out / "ready.txt").write_text(build)
            common.save(out / (uid + ".json"), dict(id=uid, kind="fix", note="测试", sent=True, installID=build,
                        created=1, screen="模拟页面", context="", rect=[0, 0, 1, 1]))
            for suffix in (".png", ".crop.png", ".base.png"):
                (out / (uid + suffix)).write_bytes(PNG)

            # PATH 只包含两个测试程序。执行器只在自己的临时副本写入，之后阻塞，等待工作台中断。
            commands = {"xcrun": 'test "$2" = get_app_container || exit 2\necho "$FIXTURE/phone"',
                        "codex": 'echo edited > App.swift\necho ready > "$FIXTURE/started"\nexec /bin/sleep 20'}
            for name, command in commands.items():
                script = temp / name
                script.write_text("#!/bin/sh\n" + command + "\n")
                script.chmod(0o700)
            env = dict(PATH=str(temp), LOOPLAB_DATA=str(home), LOOPLAB_SCOPE=json.dumps(projects.scope(config)),
                       FIXTURE=str(temp), HOME=str(temp), PYTHONDONTWRITEBYTECODE="1")
            cli = [sys.executable, "-B", "-Werror", str(common.ROOT / "Tools/loop")]
            def run(*args):
                result = subprocess.run([*cli, *args], env=env, capture_output=True, timeout=8)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(result.stderr)

            def action(state, version, restore=False, run_id=None):
                entry = dict(id=uid, source=build, state=state, round=0, version=version)
                request = dict(id=common.identifier(), entries=[entry], restore=restore)
                if run_id:
                    entry["runID"] = run_id
                    request["action"] = "stop"
                run("recycle", json.dumps(request))

            def report():
                return common.read(root / "queue.json")["items"][uid]["report"]

            with subprocess.Popen([*cli, "run"], env=env, stderr=subprocess.PIPE) as worker:
                try:
                    deadline = time.monotonic() + 6
                    while not (temp / "started").exists() and worker.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.04)
                    if worker.poll() is not None:
                        self.fail(worker.stderr.read())
                    self.assertTrue((temp / "started").exists())
                    action("working", 0, run_id=report()["operationID"])
                    _, errors = worker.communicate(timeout=6)
                    self.assertEqual(worker.returncode, 0, errors)
                    self.assertFalse(errors)
                finally:
                    if worker.poll() is None:
                        worker.terminate()
                        worker.wait(timeout=6)
            self.assertEqual(source.read_text(), "let original = 1")
            self.assertEqual(report()["state"], "stopped")
            action("stopped", 1)
            self.assertIn(uid, common.read(root / "queue.json")["trash"])
            action("stopped", 2, restore=True)
            run("sync")
            self.assertEqual(report()["state"], "stopped")
