"""独立 CLI 写回中断。执行真实队列，只有模型、Xcode 和设备安装由测试替代。"""
import os
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .test_pipeline import Sandbox
else:
    from test_pipeline import Sandbox

import agent
import common
import workflow


class WriteRecoveryTests(Sandbox):
    def test_cli_retry_resumes_without_reinvoking_model(self):
        self.boot()
        uid = self.write_ticket()
        second = self.project / "Title.swift"
        second.write_text("// title\n")
        replace = os.replace

        def command(args, *, cwd, **kwargs):
            for name in ("App.swift", "Title.swift"):
                (cwd / name).write_text("// updated\n")
            common.save(args[args.index("-o") + 1], {"answers": [
                dict(id=uid, result="fixed", reply="更新了两处")
            ]})

        def crash(src, dst):
            replace(src, dst)
            if Path(dst) == self.source:
                # 文件已替换，进程在写进度前中断。
                raise OSError("replace 后中断")

        self.override(agent.shutil, "which", return_value="stub")
        cli = self.override(agent, "command", side_effect=command)
        with patch.object(os, "replace", side_effect=crash), self.assertRaisesRegex(OSError, "replace 后"):
            workflow.Queue(self.device).run()
        self.assertEqual(self.source.read_text(), "// updated\n")
        inode = self.source.stat().st_ino
        self.assertEqual(second.read_text(), "// title\n")
        self.assertEqual(self.report(uid)["state"], "failed")
        queue = workflow.Queue(self.device)
        install = self.override(queue, "install")
        queue.run(retry=True)
        install.assert_called_once()
        cli.assert_called_once()
        self.assertEqual(inode, self.source.stat().st_ino)
        self.assertEqual(second.read_text(), "// updated\n")
        self.assertEqual(self.report(uid)["rounds"][0]["reply"], "更新了两处")

    def test_concurrent_edit_before_replace_is_kept(self):
        before = agent.sources(self.project)
        path = Path("App.swift")
        after = {path: "let updated = 1\n"}
        replace = os.replace

        def change(src, dst):
            replace(src, dst)
            if Path(dst).name == "plan.json":
                self.source.write_text("// user\n")

        with patch.object(os, "replace", side_effect=change), self.assertRaises(common.Problem):
            agent.apply_edits(self.project, before, after, self.root / "archive")
        self.assertEqual(self.source.read_text(), "// user\n")

    def test_backup_failure_changes_no_files_and_can_retry(self):
        second = self.project / "Z.swift"
        second.write_bytes(b"// old\n")
        before = agent.sources(self.project)
        after = {name: "// new\n" for name in before}
        archive = self.root / "archive"
        replace = os.replace

        def no_space(src, dst):
            if Path(dst) == archive / "after" / second.name:
                raise OSError("写满")
            replace(src, dst)

        with patch.object(os, "replace", side_effect=no_space), self.assertRaises(OSError):
            agent.apply_edits(self.project, before, after, archive)
        self.assertEqual(agent.sources(self.project), before)
        self.assertFalse((archive / "plan.json").exists())
        agent.apply_edits(self.project, before, after, archive)
        self.assertEqual(agent.sources(self.project), after)

    def test_missing_progress_or_damaged_stage_stops_retry_before_writes(self):
        second = self.project / "Z.swift"
        second.write_bytes(b"// old\n")
        before = agent.sources(self.project)
        after = {name: "// new\n" for name in before}
        archive = self.root / "archive"
        replace = os.replace

        def fail(src, dst):
            if Path(dst) == self.source:
                raise OSError("写入失败")
            replace(src, dst)

        with patch.object(os, "replace", side_effect=fail), self.assertRaises(OSError):
            agent.apply_edits(self.project, before, after, archive)
        # 第二个文件的待写内容损坏，应在第一个文件被替换前发现。
        staged = archive / "after" / second.name
        staged.write_text("// changed\n")
        self.assertRaises(common.Problem, agent.apply_edits, self.project, before, after, archive)
        staged.write_text("// new\n")
        (archive / "progress.json").unlink()
        self.assertRaises(common.Problem, agent.apply_edits, self.project, before, after, archive)
        self.assertEqual(agent.sources(self.project), before)
