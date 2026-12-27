"""在临时沙盒运行真实队列、模拟器文件协议和源码写回，全程不启动外部进程。

主流程中，测试仅替代 Xcode 所需的设置与编译结果、设备启动和 Codex 回复。
每个用例均使用全新的 Mac 存储和手机目录，避免读取用户的 .loop 或真实设备。
"""
import base64
import plistlib
from itertools import count
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import agent
import common
import target
import workflow


# 一张 1×1 的有效 PNG，检查传输完整性时可与截断的半成品区分。
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUB"
    "AScY42YAAAAASUVORK5CYII="
)


class Sandbox(unittest.TestCase):
    """每个用例独占路径；即使外部命令 mock 遗漏，测试也不得触碰 Xcode 或模型。"""

    def override(self, obj, name, *args, **kwargs):
        hook = patch.object(obj, name, *args, **kwargs)
        self.addCleanup(hook.stop)
        return hook.start()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="cart-tests-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "学习用例 示例"
        self.project.mkdir()
        self.source = self.project / "App.swift"
        self.source.write_text("let original = 1\n", encoding="utf-8")
        self.home = self.root / "mac"
        self.config = dict(project=str(self.project), scheme="Cart", bundle="dev.study.tests",
                           platform="sim", device="SIM-TEST", team="")
        for module in (common, workflow, target):
            self.override(module, "HOME", self.home)
        self.override(common, "CONFIG", self.home / "selection.json")
        self.override(common.subprocess, "Popen", side_effect=AssertionError("测试禁止启动外部进程"))
        # 不修改系统 time 模块本身。每次读取时钟前进一秒，测试掉线超时也无需真实等待。
        clock = SimpleNamespace(time=time.time, monotonic=count().__next__, sleep=lambda _: None)
        self.override(workflow, "time", clock)
        self.override(target, "time", clock)
        self.device = target.Target(self.config)
        self.phone = self.root / "phone" / target.CONTAINER
        self.out = self.phone / "out"
        self.out.mkdir(parents=True)
        self.command = self.override(target, "command", side_effect=self.locate_container)
        self.build = common.identifier()

    def locate_container(self, command, **kwargs):
        self.assertEqual(command, ["xcrun", "simctl", "get_app_container", self.device.udid,
                                   self.device.bundle, "data"])
        return str(self.root / "phone")

    def receipt(self, build):
        return dict(id=build, target=self.device.udid, bundle=self.device.bundle, at=1.0)

    def boot(self):
        """建立已有合法安装。通过真实 pull 和 confirm_boot 产生回执。"""
        common.save(self.device.root / "attempt.json", self.receipt(self.build))
        (self.out / "ready.txt").write_text(self.build, encoding="utf-8")
        self.device.pull()
        self.assertEqual(self.device.confirm_boot()["id"], self.build)

    def write_ticket(self, kind="fix", *, sent=True, **changes):
        uid = common.identifier()
        ticket = dict(id=uid, note="按钮被遮挡" if kind == "fix" else "为什么免运费？",
                      kind=kind, created=2.0, sent=sent, installID=self.build,
                      screen="购物车", context="浅色", rect=[0.4, 0.6, 0.35, 0.15])
        ticket.update(changes)
        for suffix in (".png", ".base.png", ".crop.png"):
            (self.out / (uid + suffix)).write_bytes(PNG)
        common.save(self.out / (uid + ".json"), ticket)
        return uid

    def decision(self, uid, number, **changes):
        decision = dict(id=uid, number=number, action="accept", comment="")
        decision.update(changes)
        common.save(self.out / f"{uid}.{number}.decision.json", decision)

    def report(self, uid):
        return common.read(self.device.root / "queue.json")["items"][uid]["report"]

    def reply(self, _destination, rows, check_stop=None):
        return {row["ticket"]["id"]: dict(id=row["ticket"]["id"], reply="已处理",
                                           result="fixed" if row["ticket"]["kind"] == "fix" else "answered")
                for row in rows}


class CommonTests(Sandbox):
    def test_idle_summary_does_not_keep_last_install_message(self):
        # 同步时发生的手机验收不经过新的构建命令，空闲摘要必须取自队列。
        self.boot()
        uid = self.write_ticket("ask")
        queue = workflow.Queue(self.device)
        with patch.object(agent, "resolve", side_effect=self.reply):
            queue.run()
        common.status("等待验收")
        self.decision(uid, 1)
        queue.sync()
        self.assertEqual(workflow.snapshot(self.config)["message"], "全部标注已验收")

    def test_storage_isolates_project_device_scheme_and_team(self):
        key = common.storage(self.config)
        self.assertEqual(key, common.storage(dict(reversed(list(self.config.items())))))
        for field in self.config:
            with self.subTest(field=field):
                self.assertNotEqual(key, common.storage(dict(self.config, **{field: "other"})))

    def test_atomic_save_refuses_link_and_keeps_previous_data_on_replace_error(self):
        path = self.home / "state.json"
        common.save(path, {"phase": "draft"})
        with patch.object(common.os, "replace", side_effect=OSError("模拟磁盘写入失败")):
            with self.assertRaises(OSError):
                common.save(path, {"phase": "sent"})
        self.assertEqual(common.read(path), {"phase": "draft"})
        self.assertEqual(list(self.home.iterdir()), [path])
        link = self.home / "alias.json"
        link.symlink_to(path)
        with self.assertRaises(common.Problem):
            common.save(link, {"phase": "broken"})
        self.assertEqual(common.read(path), {"phase": "draft"})

    def test_lock_released_on_failure_and_read_only_snapshot_sees_busy(self):
        with self.assertRaisesRegex(RuntimeError, "模拟中断"):
            with common.exclusive():
                self.assertTrue(workflow.snapshot(self.config)["busy"])
                with self.assertRaises(common.Problem):
                    with common.exclusive():
                        self.fail("不应取得第二个写入锁")
                raise RuntimeError("模拟中断")
        self.assertFalse(workflow.snapshot(self.config)["busy"])


class EngineeringTests(Sandbox):
    def test_archive_preserves_exact_source_bytes_and_detects_line_end_changes(self):
        original = b"let x = 1\r\n"
        self.source.write_bytes(original)
        before = agent.sources(self.project)
        changed = {Path("App.swift"): "let x = 2\r\n"}
        archive = self.root / "archive"
        self.source.write_bytes(original.replace(b"\r\n", b"\n"))
        with self.assertRaises(common.Problem):
            agent.apply_edits(self.project, before, changed, archive)
        self.source.write_bytes(original)
        agent.apply_edits(self.project, before, changed, archive)
        self.assertEqual((archive / "before/App.swift").read_bytes(), original)
        self.assertEqual(self.source.read_bytes(), b"let x = 2\r\n")

    def test_source_copy_is_bounded_to_swift_files_in_the_selected_worktree(self):
        outside = self.root / "not-selected"
        outside.mkdir()
        sensitive = outside / "Other.swift"
        sensitive.write_text("outside")
        (self.project / "shortcut.swift").symlink_to(sensitive)
        (self.project / "linked").symlink_to(outside, target_is_directory=True)
        (self.project / "not-swift.txt").write_text("excluded")
        for path in (".working", "Pods", "UITests", "Cart.xcodeproj", "DerivedData", "node_modules"):
            common.save_bytes(self.project / path / "Skip.swift", b"excluded")
        self.assertEqual(agent.sources(self.project), {Path("App.swift"): "let original = 1\n"})

    def test_writeback_refuses_concurrent_user_changes_and_file_set_changes(self):
        before = agent.sources(self.project)
        archive = self.root / "diff"
        for after in ({}, {**before, Path("Extra.swift"): "new"}, {Path("App.swift"): "  "}):
            with self.subTest(after=after), self.assertRaises(common.Problem):
                agent.apply_edits(self.project, before, after, archive)
        self.assertEqual(agent.sources(self.project), before)
        self.source.write_text("let human = 2\n")
        with self.assertRaises(common.Problem):
            agent.apply_edits(self.project, before, {Path("App.swift"): "let agent = 3"}, archive)
        self.assertEqual(self.source.read_text(), "let human = 2\n")

    def test_codex_transaction_uses_only_private_copy_and_archives_change(self):
        self.boot()
        uid = self.write_ticket()
        queue = workflow.Queue(self.device)
        queue.sync()
        before = self.source.read_text()
        changed = "let original = 2\n"
        workspaces = []

        def fake_cli(args, *, cwd, stdin, **kwargs):
            workspaces.append(cwd)
            self.assertNotEqual(cwd.resolve(), self.project)
            self.assertEqual(args[args.index("--sandbox") + 1], "workspace-write")
            self.assertEqual(args.count("--image"), 2)
            self.assertIn(uid, stdin.decode())
            self.assertEqual(list(cwd.iterdir()), [cwd / "App.swift"])
            (cwd / "App.swift").write_text(changed)
            self.assertEqual(self.source.read_text(), before)
            common.save(args[args.index("-o") + 1], {"answers": [
                dict(id=uid, result="fixed", reply="已修正")
            ]})

        self.override(agent.shutil, "which", return_value="stub")
        self.override(agent, "command", side_effect=fake_cli)
        agent.resolve(self.device, [queue.rows[uid]])
        self.assertFalse(workspaces[0].exists())
        self.assertEqual(self.source.read_text(), changed)
        runs = list((self.device.root / "runs").iterdir())
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0] / "before/App.swift").read_text(), before)
        self.assertIn("+let original = 2", (runs[0] / "changes.diff").read_text())

    def test_ask_sandbox_and_change_validation(self):
        self.boot()
        uid = self.write_ticket("ask")
        original = self.source.read_text()
        queue = workflow.Queue(self.device)
        queue.sync()

        def fake_cli(args, *, cwd, **kwargs):
            self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
            # 即便不遵守只读约定的模拟 CLI 修改了临时副本，宿主也必须拒绝写回。
            (cwd / "App.swift").write_text("changed")
            common.save(args[args.index("-o") + 1], {"answers": [
                dict(id=uid, result="answered", reply="解释")
            ]})

        self.override(agent.shutil, "which", return_value="stub")
        self.override(agent, "command", side_effect=fake_cli)
        with self.assertRaises(common.Problem):
            agent.resolve(self.device, [queue.rows[uid]])
        self.assertEqual(self.source.read_text(), original)

    def test_answers_must_be_unique_complete_and_backed_by_a_change(self):
        batch = [{"ticket": dict(id=key, kind=key)} for key in ("fix", "ask")]
        fix = dict(id="fix", result="fixed", reply="修好了")
        ask = dict(id="ask", result="answered", reply="按金额计算")
        for replies, changed in (([fix], True), ([fix, fix], True), ([fix, ask], False),
                                 ([fix, dict(ask, result="fixed")], True),
                                 ([fix, dict(ask, id="other")], True),
                                 ([fix, dict(ask, reply=" ")], True)):
            with self.subTest(replies=replies), self.assertRaises(common.Problem):
                agent.validate_answers(batch, {"answers": replies}, changed)
        self.assertEqual(agent.validate_answers(batch, {"answers": [ask, fix]}, True),
                         {"fix": fix, "ask": ask})


class TransferTests(Sandbox):
    def test_signed_permissions_require_xml_selected_team_and_real_boolean(self):
        # 用固定的虚拟团队测试 XML 模式和错误路径，绝不读取本机签名或证书。
        app = self.root / "Cart.app"
        def xml(team, debug):
            return plistlib.dumps({"get-task-allow": debug,
                                   "com.apple.developer.team-identifier": team}).decode()
        self.command.side_effect = None
        self.command.return_value = xml("PERSONAL00", True)
        target.verify_development_team(app, "PERSONAL00")
        self.command.assert_called_once_with(["codesign", "-d", "--entitlements", "-", "--xml", app])
        for data in ("[Dict]", "<?xml version='1.0'?><plist>", xml("OTHER00000", True),
                     xml("PERSONAL00", False), xml("PERSONAL00", 1), xml("PERSONAL00", "true")):
            with self.subTest(value=data), self.assertRaises(common.Problem):
                self.command.return_value = data
                target.verify_development_team(app, "PERSONAL00")

    def test_current_attempt_must_match_device_bundle_and_boot_record(self):
        self.boot()
        old = common.read(self.device.root / "installed.json")
        new = common.identifier()
        new_receipt = self.receipt(new)
        common.save(self.device.root / "attempt.json", new_receipt)
        self.assertIsNone(self.device.confirm_boot())
        self.assertEqual(common.read(self.device.root / "installed.json"), old)
        (self.out / "ready.txt").write_text(new)
        self.device.pull()
        for field in ("target", "bundle"):
            with self.subTest(field=field):
                common.save(self.device.root / "attempt.json", dict(new_receipt, **{field: "other"}))
                self.assertIsNone(self.device.confirm_boot())
                self.assertFalse((self.device.root / "receipts" / (new + ".json")).exists())
        common.save(self.device.root / "attempt.json", new_receipt)
        self.assertEqual(self.device.confirm_boot(), new_receipt)
        self.assertEqual(common.read(self.device.root / "installed.json"), new_receipt)

    def test_absent_device_ready_never_uses_cached_marker(self):
        self.boot()
        (self.out / "ready.txt").unlink()
        with self.assertRaises(common.Problem):
            workflow.Queue(self.device).sync()

    def test_escaping_directories_and_linked_inbox_are_rejected(self):
        saved = self.phone.with_name("other")
        self.phone.rename(saved)
        self.phone.symlink_to(self.root / "mac", target_is_directory=True)
        with self.assertRaises(common.Problem):
            self.device.container()
        self.phone.unlink()
        saved.rename(self.phone)
        (self.phone / "in").symlink_to(self.home, target_is_directory=True)
        with self.assertRaises(common.Problem):
            self.device.push([dict(id=common.identifier(), state="draft")])

    def test_partial_files_and_foreign_receipts_do_not_create_tasks(self):
        self.boot()
        uid = self.write_ticket()
        photo = self.out / (uid + ".base.png")
        photo.write_bytes(PNG[:-4])
        self.write_ticket(installID=common.identifier())
        foreign = common.identifier()
        common.save(self.device.root / "receipts" / (foreign + ".json"),
                    dict(self.receipt(foreign), target="other-device"))
        self.write_ticket(installID=foreign)
        (self.out / "private.json").write_text("{}")
        alias = self.out / (common.identifier() + ".json")
        alias.symlink_to(self.out / (uid + ".json"))
        broken = self.out / (common.identifier() + ".json")
        broken.write_bytes(b'{"id":')
        queue = workflow.Queue(self.device)
        queue.sync()
        self.assertFalse(queue.rows)
        for path in (photo, alias, broken, self.out / "private.json"):
            self.assertFalse((self.device.local / path.name).exists())
        photo.write_bytes(PNG)
        queue.sync()
        queue.sync()
        self.assertEqual(list(queue.rows), [uid])

    def test_real_device_launch_options_are_before_bundle_id(self):
        # Bundle ID 之后的 token 会成为 App 的启动参数，不能把设备选择放在后面。
        physical = target.Target(dict(self.config, platform="device"))
        self.command.side_effect = None
        physical.launch(self.root / "Cart.app")
        commands = [request.args[0] for request in self.command.call_args_list]
        self.assertEqual(len(commands), 2)
        self.assertEqual(commands[0][3:5], ["install", "app"])
        self.assertEqual(commands[1][3:5], ["process", "launch"])
        self.assertEqual(commands[1][-1], physical.bundle)
        for args in commands:
            self.assertEqual(args[args.index("--device") + 1], physical.udid)
            self.assertLess(args.index("--timeout"), len(args) - 2)


class FlowTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.boot()
        self.queue = workflow.Queue(self.device)
        self.codex = self.override(agent, "resolve", side_effect=self.reply)
        self.override(target, "settings", return_value={
            "PRODUCT_BUNDLE_IDENTIFIER": self.device.bundle, "FULL_PRODUCT_NAME": "Cart.app"
        })
        self.compiler = self.override(target, "compile_overlay", return_value=self.root / "Cart.app")
        self.launch = self.override(self.device, "launch", side_effect=self.new_build)

    def new_build(self, _app):
        """模拟新版本的进程启动回执。每次实际安装产生不同 ID，复拍须由测试单独触发。"""
        current = common.read(self.device.root / "attempt.json")
        (self.out / "ready.txt").write_text(current["id"])
        self.build = current["id"]

    def after(self, uid, number):
        (self.out / f"{uid}.{number}.after.png").write_bytes(PNG)
        self.queue.sync()
        self.assertEqual(self.report(uid)["state"], "review")

    def test_malformed_ticket_bounds_numbers_and_scalar_limits(self):
        uid = self.write_ticket()
        valid = common.read(self.out / (uid + ".json"))
        self.assertTrue(workflow.valid_ticket(dict(valid, note="🍊" * 1200), uid))
        for kwargs in (dict(note="  \t"), dict(note="🍊" * 1201), dict(note="\ud800"),
                       dict(kind="unknown"), dict(sent=1), dict(created=float("nan")),
                       dict(rect=[0, 0, False, 1]), dict(rect=[0, 0, 1, 0]),
                       dict(rect=[0.5, 0.5, 1, 1]), dict(rect=[0, 0, float("inf"), 0.5]),
                       dict(installID="../other"), dict(id=common.identifier())):
            with self.subTest(keys=list(kwargs)):
                self.assertFalse(workflow.valid_ticket(dict(valid, **kwargs), uid))

    def test_drafts_do_not_run_and_asks_do_not_install(self):
        uid = self.write_ticket("ask", sent=False)
        self.queue.run()
        self.assertEqual(self.report(uid)["state"], "draft")
        self.codex.assert_not_called()
        args = SimpleNamespace(id=uid, op="send")
        self.queue.action(args)
        with self.assertRaises(common.Problem):
            self.queue.action(args)
        self.queue.run()
        self.queue.run()
        self.codex.assert_called_once()
        self.compiler.assert_not_called()
        self.launch.assert_not_called()
        report = self.report(uid)
        self.assertEqual(report["state"], "answered")
        self.assertEqual(report["rounds"][0]["installID"], "")

    def test_one_build_per_batch_and_no_second_install_while_waiting(self):
        first, second, ask = self.write_ticket(), self.write_ticket(), self.write_ticket("ask")
        old = self.build
        self.queue.run()
        self.assertNotEqual(old, self.build)
        self.assertEqual(self.report(ask)["state"], "answered")
        self.assertEqual(self.report(ask)["rounds"][0]["installID"], "")
        for uid in (first, second):
            report = self.report(uid)
            self.assertEqual(report["state"], "waiting")
            self.assertEqual(report["rounds"][0]["installID"], self.build)
        self.after(first, 1)
        with self.assertRaises(common.Problem):
            self.queue.install([])
        self.queue.run()
        self.after(second, 1)
        self.queue.action(SimpleNamespace(id=first, op="accept", number=1))
        self.assertEqual(self.report(first)["state"], "accepted")
        self.assertEqual(self.report(second)["state"], "review")
        self.codex.assert_called_once()
        self.assertEqual(len(self.codex.call_args.args[1]), 3)
        self.compiler.assert_called_once()
        self.launch.assert_called_once()

    def test_wrong_install_and_prior_round_do_not_produce_after(self):
        uid = self.write_ticket()
        self.queue.run()
        (self.out / f"{uid}.1.after.png").write_bytes(PNG)
        expected = self.build
        # 前一次安装的截图已存在，但同 Bundle 的另一次独立安装正在运行。
        self.build = common.identifier()
        self.boot()
        self.queue.sync()
        self.assertEqual(self.report(uid)["state"], "waiting")
        with self.assertRaises(common.Problem):
            self.queue.action(SimpleNamespace(id=uid, op="accept", number=1))
        self.build = expected
        self.boot()
        self.queue.sync()
        self.assertEqual(self.report(uid)["state"], "review")
        self.queue.action(SimpleNamespace(id=uid, op="return", number=1, comment=" 键盘弹出后仍被挡 "))
        self.queue.run()
        report = self.report(uid)
        self.assertEqual(report["state"], "waiting")
        self.assertEqual([r["request"] for r in report["rounds"]], ["按钮被遮挡", "键盘弹出后仍被挡"])
        self.assertNotEqual(report["rounds"][0]["installID"], report["rounds"][1]["installID"])
        self.after(uid, 2)
        for op in ("accept", "return"):
            with self.subTest(op=op), self.assertRaises(common.Problem):
                self.queue.action(SimpleNamespace(op=op, id=uid, number=1, comment="过期意见"))
        self.decision(uid, 1)
        self.queue.sync()
        self.assertEqual(self.report(uid)["state"], "review")
        self.decision(uid, 2)
        self.queue.sync()
        self.assertEqual(self.report(uid)["state"], "accepted")
        self.queue.run()
        self.assertEqual(self.codex.call_count, 2)

    def test_invalid_phone_decision_is_ignored_without_blocking_other_rows(self):
        uid, other = self.write_ticket("ask"), self.write_ticket("ask")
        self.queue.run()
        self.decision(other, 1)
        path = self.out / f"{uid}.1.decision.json"
        for invalid in (dict(number=True), dict(number=1.0), dict(number=0), dict(number=2),
                        dict(action="return", comment=" \n"), dict(action="return", comment="果" * 2001),
                        dict(action="unknown"), dict(id=other)):
            with self.subTest(values=invalid):
                data = dict(id=uid, action="accept", number=1)
                data.update(invalid)
                common.save(path, data)
                self.queue.sync()
                self.assertEqual(self.report(other)["state"], "accepted")
                self.assertEqual(self.report(uid)["state"], "answered")
        self.decision(uid, 1, action="return", comment="梨" * 2000)
        self.queue.sync()
        self.assertEqual(self.report(uid)["state"], "sent")
        self.queue.run()
        self.queue.sync()
        self.assertEqual(self.report(uid)["state"], "answered")
        self.assertEqual(len(self.report(uid)["rounds"]), 2)
        self.assertEqual(len(self.report(other)["rounds"]), 1)
        self.compiler.assert_not_called()

    def test_install_retry_without_existing_container_keeps_the_codex_reply(self):
        uid, ask = self.write_ticket(), self.write_ticket("ask")
        self.launch.side_effect = common.Problem("模拟安装失败")
        with self.assertRaisesRegex(common.Problem, "模拟安装失败"):
            self.queue.run()
        self.assertEqual(self.report(uid)["state"], "failed")
        self.assertEqual(self.report(ask)["state"], "answered")
        self.assertEqual(self.report(uid)["rounds"][0]["installID"], "")
        prior = self.report(uid)["rounds"][0]["reply"]

        # 若重试时先拉、推容器，就会在到达安装步骤之前失败。
        def reconnect(app):
            self.command.side_effect = self.locate_container
            self.new_build(app)

        self.command.side_effect = common.Problem("安装前容器不可用")
        self.launch.side_effect = reconnect
        self.queue = workflow.Queue(self.device)
        self.queue.run(retry=True)
        self.codex.assert_called_once()
        self.assertEqual(self.launch.call_count, 2)
        self.assertEqual(self.report(uid)["state"], "waiting")
        self.assertEqual(len(self.report(uid)["rounds"]), 1)
        self.assertEqual(self.report(uid)["rounds"][0]["reply"], prior)
        self.after(uid, 1)

    def test_install_command_success_without_fresh_boot_cannot_publish_after(self):
        """安装命令返回 0，只能证明进程已退出。必须再收到这一次的新包启动回执。"""
        uid = self.write_ticket()
        self.launch.side_effect = None
        with self.assertRaisesRegex(common.Problem, "启动凭证"):
            self.queue.run()
        self.assertEqual(self.report(uid)["state"], "failed")
        self.assertEqual(self.report(uid)["rounds"][0]["installID"], "")
        self.assertEqual(common.read(self.device.root / "installed.json")["id"], self.build)
        failed = common.read(self.device.root / "attempt.json")["id"]
        self.assertNotEqual(self.build, failed)
        self.assertFalse((self.device.root / "receipts" / (failed + ".json")).exists())

    def test_agent_failure_requires_explicit_retry(self):
        uid = self.write_ticket()
        self.codex.side_effect = common.Problem("模拟服务中断")
        with self.assertRaises(common.Problem):
            self.queue.run()
        self.codex.side_effect = self.reply
        self.queue = workflow.Queue(self.device)
        self.queue.run()
        self.assertEqual(self.report(uid)["state"], "failed")
        self.assertFalse(self.report(uid)["rounds"])
        self.codex.assert_called_once()
        self.queue.run(retry=True)
        self.assertEqual(self.codex.call_count, 2)
        self.launch.assert_called_once()
        self.after(uid, 1)
        with self.assertRaises(common.Problem):
            self.queue.run(retry=True)

    def test_interrupted_process_recovers_to_failed_not_automatic_resubmission(self):
        uid = self.write_ticket()
        self.queue.sync()
        for state, resume in (("working", "agent"), ("building", "install")):
            with self.subTest(state=state):
                self.queue.rows[uid]["report"]["state"] = state
                self.queue.flush()
                restarted = workflow.Queue(self.device)
                restarted.run()
                self.assertEqual(self.report(uid)["state"], "failed")
                self.assertEqual(restarted.rows[uid]["resume"], resume)
        self.codex.assert_not_called()
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
