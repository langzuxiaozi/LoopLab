"""当前登录会话内的项目监听。只管理本工程生成的服务，不写入系统或用户登录项目。"""
import hashlib
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import time

import common
from common import Problem
import workflow


def binding(scope, thread):
    """作用域已经绑定工程路径、应用目标、设备和团队。启动参数不写出真实线程号。"""
    return hashlib.sha256((scope + "/" + thread).encode()).hexdigest()


def label():
    # 不同 checkout 的工作台互不接管。所有设备共享同一服务名，避免切换后同时启动两个任务。
    return "dev.looplab.session." + hashlib.sha256(str(common.ROOT).encode()).hexdigest()[:20]


def domain():
    return "gui/" + str(os.getuid())


def _control(*args):
    """仅用明确的用户域和固定参数。print 输出可能含进程环境，不能转发给工作台或日志。"""
    try:
        r = subprocess.run(["/bin/launchctl", *args], capture_output=True, timeout=12,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Problem("无法访问当前登录会话的后台服务，请核对状态后重试") from exc
    if args[0] == "print" and r.returncode == 113:
        return None
    if r.returncode:
        raise Problem(f"后台服务 {args[0]} 未成功，系统返回 {r.returncode}，请重新检查当前登录状态")
    return r.stdout


def _file():
    return common.HOME / (label() + ".plist")


def _supported(c):
    return common.HOME == common.ROOT / ".loop/phone" and c.get("platform") == "device"


def state(c):
    """系统载入、监听锁、当前进程的原生握手分别核对。历史心跳不能证明本次已连接。"""
    root = common.storage(c)
    terminal = workflow.worker_running(root)
    info = dict(supported=_supported(c), scopeID=root.name, enabled=False, running=False,
                ready=False, terminal=terminal, message="终端正在监听" if terminal else "后台未启用")
    if not info["supported"]:
        info["message"] = "仅真机工作台的专用会话支持后台监听"
        return info
    raw = _control("print", domain() + "/" + label())
    if raw is None:
        return info
    match = re.search(r"(?m)^\s*pid = (\d+)\s*$", raw)
    health = common.read(root / "native-status.json", {})
    meta = common.read(root / "queue.json", {}).get("mcp", {})
    ready, message = workflow.worker_health(root, meta, health, int(match[1]) if match else None)
    info.update(enabled=True, running=bool(match), ready=bool(match and ready), terminal=False,
                message=((message or "后台进程启动中，等待 MCP 连接") if match else "服务已载入，正在等待重启"))
    return info


def _spec(c, thread):
    # launchd 不读取 shell 初始化文件。只指定运行 Codex 和 Xcode 所需的程序搜索路径，
    # 不继承终端中的会话、私有令牌、签名参数、代理地址等环境变量。
    path = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    for name in ("codex", "node"):
        program = shutil.which(name)
        if not program or not Path(program).is_absolute():
            raise Problem("未找到 " + name + "，请先核对 Codex CLI 与 Node 路径")
        path.append(str(Path(program).parent))
    return dict(Label=label(), WorkingDirectory=str(common.ROOT),
                ProgramArguments=[str(common.ROOT / "Tools/phone-agent"), "listen", "--binding",
                                  binding(common.storage(c).name, thread)],
                RunAtLoad=True, KeepAlive=dict(SuccessfulExit=False), ThrottleInterval=30,
                EnvironmentVariables=dict(PATH=os.pathsep.join(dict.fromkeys(path))))


def change(c, action, expected):
    """由已持有工作台独占锁的用户命令调用。只续用已确认过的线程，不创建或重新绑定。"""
    import native_agent
    if not _supported(c) or c != common.selection():
        raise Problem("请在真机工作台选择已绑定的工程和设备")
    root = common.storage(c)
    data = common.read(root / "queue.json", {})
    m = data.get("mcp", {})
    # 手动同步冻结的未投递批次需要原监听器才能继续。不能为已开始的回合切换进程。
    blocked = m.get("active") and not (action == "start" and workflow.native_waiting(data))
    if blocked or any(row["report"]["state"] in ("working", "stopping", "building", "waiting")
                              for row in data.get("items", {}).values()):
        raise Problem("请等待当前批次完成构建和复拍后再切换监听方式")
    info = state(c)
    if expected != (m.get("bound") or ""):
        raise Problem("专用会话已变化，请刷新后再操作")
    if action == "stop":
        if info["enabled"]:
            _control("bootout", domain() + "/" + label())
            # bootout 返回时旧进程可能尚未释放监听锁。不能将这个短窗口识别成新终端。
            deadline = time.monotonic() + 3
            while workflow.worker_running(root) and time.monotonic() < deadline:
                time.sleep(0.05)
        return
    if action != "start" or not common.valid_id(expected):
        raise Problem("请先激活并核对原生专用线程")
    workflow.require_peer_idle(c)
    target = native_agent.selected()
    native_agent.current(target, expected)
    saved = common.read(root / "native-thread.json", {})
    if saved.get("thread") != expected or saved.get("rules") != native_agent.revision(c):
        raise Problem("授权或专用线程发生变化，请重新核对")
    if info["enabled"]:
        return
    if info["terminal"]:
        raise Problem("已有终端监听，请先在该终端结束前台监听，保留专用绑定")
    common.save_bytes(_file(), plistlib.dumps(_spec(c, expected)))
    _control("bootstrap", domain(), str(_file()))
