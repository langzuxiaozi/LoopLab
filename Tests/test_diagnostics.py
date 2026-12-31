"""直接走终端入口，验证离线操作只碰当前工作台，诊断失败也不影响交付。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Tools"))
import common
import operation_log as log


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.config = dict(project=str(home), scheme="Sample", bundle="dev.sample.app",
                           platform="sim", device="SIM-TEST", team="")
        common.save(home / "selection.json", self.config)
        self.env = dict(os.environ, LOOPLAB_DATA=str(home))
        self.env.pop("LOOPLAB_SCOPE", None)
        with patch.object(common, "HOME", home):
            self.root = common.storage(self.config)
        self.path = self.root / "operations.json"

    def cli(self, *args):
        return subprocess.check_output([ROOT / "Tools/loop", *args], env=self.env, timeout=15, text=True)

    def test_summary_does_not_read_queue_or_store_arguments(self):
        queue = self.root / "queue.json"
        common.save_bytes(queue, b"broken")
        self.assertEqual(json.loads(self.cli("diagnostics")), dict(version=1, events=[]))
        self.assertFalse(self.path.exists())
        build = common.identifier()
        with patch.object(log.time, "monotonic", side_effect=[2, 2.125]):
            with log.measure(self.root, "build", build=build, batch="private"):
                pass
        with self.assertRaisesRegex(OSError, "private"):
            with log.measure(self.root, "transfer", failures_only=True):
                raise OSError("private")
        with log.measure(self.root, "transfer", failures_only=True):
            pass
        with log.measure(self.root, "private"):
            pass
        events = json.loads(self.cli("diagnostics"))["events"]
        self.assertEqual([(e["phase"], e["result"]) for e in events], [("build", "ok"), ("transfer", "io")])
        self.assertEqual((events[0]["elapsedMS"], events[0]["build"]), (125, build))
        self.assertNotIn("private", self.path.read_text())
        self.assertEqual(queue.read_bytes(), b"broken")

    def test_bounded_and_defensive(self):
        for _ in range(log.LIMIT + 2):
            with log.measure(self.root, "mapping"):
                pass
        events = log.recent(self.root)
        self.assertEqual(len(events), log.LIMIT)
        common.save(self.path, [dict(events[0], note="secret"), dict(events[0], build="private"), events[1]])
        self.assertEqual(log.recent(self.root), [events[1]])
        for malformed in (b"[]"+b" "*65536, b"{", b'[{"phase": []}]'):
            self.path.write_bytes(malformed)
            self.assertEqual(log.recent(self.root), [])
        other = self.root / "other.json"
        self.path.rename(other)
        self.path.symlink_to(other)
        with log.measure(self.root, "recover"):
            pass
        self.assertEqual(other.read_bytes(), malformed)

    def test_original_exception_wins_and_interruption_is_recorded(self):
        with patch.object(log, "save", side_effect=OSError("disk")):
            with self.assertRaisesRegex(common.Problem, "build"):
                with log.measure(self.root, "build"):
                    raise common.Problem("build")
        with self.assertRaises(KeyboardInterrupt):
            with log.measure(self.root, "writeback"):
                raise KeyboardInterrupt
        self.assertEqual(log.recent(self.root)[0]["result"], "interrupted")

    def test_offline_abandon_cli(self):
        uid, build = common.identifier(), common.identifier()
        report = dict(state="waiting", rounds=[dict(number=2, result="fixed", installID=build)])
        queue = self.root / "queue.json"
        common.save(queue, dict(items={uid: dict(report=report)}))
        self.cli("abandon", uid, "2", build)
        final = common.read(queue)["items"][uid]["report"]
        self.assertEqual(final["state"], "unverified")
        self.assertEqual(final["rounds"][0]["verification"], "abandoned")
