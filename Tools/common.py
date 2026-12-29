"""LoopLab 本地命令的公共边界。除 Xcode 和 Codex 外只依赖系统 Python 3.9。"""
import contextlib
from collections import deque
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("LOOPLAB_DATA", ROOT / ".loop")).expanduser().resolve()
CONFIG = HOME / "selection.json"


class Problem(Exception):
    """可展示给用户的可恢复问题，避免把原始调用栈或凭据带进界面。"""


def identifier():
    return str(uuid.uuid4()).upper()


def valid_id(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def read(path, default=None):
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return default


def save_bytes(path, data):
    """原目录内先完整写入，再替换。读者不会看到半个 JSON 或 PNG。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise Problem("拒绝覆盖符号链接")
    # 临时文件放在目标目录，因为 os.replace 不能跨文件系统原子替换。退出 with 关闭文件后
    # 才替换目录项。原子性只覆盖这一个文件，整组截图是否就绪还要看发送清单。
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = tmp.name
        tmp.write(data)
    try:
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def save(path, data):
    save_bytes(path, json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode())


def selection():
    return read(CONFIG, dict(project="", scheme="", bundle="",
                             device="", platform="sim", team=""))


def dependency_manifest(name):
    """通过依赖清单识别本地包。路径依赖可以使用任意目录名，不能只看是否叫 Pods。"""
    return name in ("Package.swift", "Podfile") or name.endswith((".podspec", ".podspec.json"))


def excluded_directory(name):
    """选择子目录、自动扫描和编译清单共用同一个边界，避免直接选中被排除目录的子目录。"""
    lower = name.casefold()
    key = lower.replace("-", "").replace("_", "").replace(" ", "")
    return (lower.startswith(".") or lower.endswith((".xcodeproj", ".xcworkspace", ".framework",
            ".xcframework", ".bundle", ".app", ".appex", ".dsym", "tests"))
            or key in {"deriveddata", "build", "buildproducts", "pods", "carthage", "nodemodules",
                       "generated", "generatedsources", "derivedsources", "vendor", "vendors",
                       "vendored", "thirdparty", "thirdparties", "external", "externals",
                       "sourcepackages", "checkouts", "xcuserdata"})


def package_directory(root, project):
    """只检查选中目录至工程之间的路径，工作区根目录的 Podfile 不影响独立 App 子目录。"""
    current = root
    while True:
        if any(dependency_manifest(item.name) for item in current.iterdir()):
            return True
        if current == project or current.parent == project:
            return False
        current = current.parent


def edit_root(config, *, registering=False):
    """根目录只限定路径边界，跨组件编辑另外要求绑定到当前目标的文件清单。"""
    project = Path(config["project"])
    root = Path(config.get("sourceRoot", config["project"]))
    if (not project.is_absolute() or not root.is_absolute() or root.resolve()!=root
            or not root.is_relative_to(project) or not root.is_dir()
            or any(map(excluded_directory, root.relative_to(project).parts))
            or project == Path("/") or project == Path.home() or ROOT.is_relative_to(project)):
        raise Problem("请指定当前工程内真实、独立的业务源码目录，不能使用链接、依赖或工具根目录")
    if not registering and (package_directory(root, project) or
                            (root == project and config.get("sourceRoot") and config.get("bundle")
                             and config.get("target") and config.get("container"))):
        # 登记丢失时不能退回整棵目录扫描。旧版手工登记已有独立的成员校验。
        from target_scope import policy
        if not policy(config):
            raise Problem("请重新保存工程，由所选 App Target 确认业务源码范围")
    return root


def storage(config):
    # 同一个 Bundle ID 可能属于不同副本；缓存、回执和待办必须按全部维度隔离。
    key = json.dumps(config, sort_keys=True).encode()
    return HOME / hashlib.sha256(key).hexdigest()[:24]


def peer_home():
    """只有同一份工程的普通窗口和真机窗口互为对端。测试或自定义目录保持独立。"""
    desktop = ROOT / ".loop"
    phone = desktop / "phone"
    if HOME == desktop:
        return phone
    if HOME == phone:
        return desktop
    return None


@contextlib.contextmanager
def exclusive(wait=0):
    """整个一次交付只有一名所有者。进程退出即由系统解除锁，快照读取无需排队。"""
    # 保留已运行的真机服务持有的原锁。两个窗口共用写锁，但配置、历史和安装凭证各自存放。
    folder = ROOT / ".loop/phone" if peer_home() else HOME
    if folder.is_symlink() or (folder / "owner.lock").is_symlink():
        raise Problem("拒绝通过链接访问工作台写锁")
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder != HOME:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 各进程锁定同一个长期存在的文件。若把锁加在会被 save_bytes 替换的 JSON 上，
    # 另一个进程重新打开路径时会得到新的 inode，双方就可能同时进入写入区。
    with (folder / "owner.lock").open("a") as lock:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as error:
                # MCP 请求可短暂让出给工作台轮询。只读界面默认立即返回忙状态。
                if time.monotonic() >= deadline:
                    raise Problem("另一项同步、构建或修复正在进行") from error
                time.sleep(0.1)
        yield


def status(message):
    save(HOME / "status.json", {"message": message, "time": time.time()})


# Clang、Swift 和 Xcode 都把诊断级别放在行首或工具名、文件位置后的冒号之后。
# Objective-C 方法的 error: 选择器不满足这个边界，不能挤掉真正的编译错误。
_ERROR = re.compile(r"(?:^|:[ \t]+)(?:fatal[ \t]+)?error:(?=[ \t]|$)", re.IGNORECASE)


def _failure_summary(lines):
    """只保留最近五条不同的诊断。命令没有标准诊断时仍展示其末尾输出。"""
    errors, tail = {}, deque(maxlen=5)
    for line in lines:
        line = line.strip()
        if not line:
            continue
        # 大型工作区的编译命令可能占整行数万字节，只对包含级别标识的行匹配诊断格式。
        has_error = "error:" in line.lower()
        if "NSLocalizedFailureReason" in line or (has_error and _ERROR.search(line)):
            # 同一错误可能同时写入 stdout 和 stderr，重复行只占一个展示位置。
            if line not in errors:
                if len(errors) == 5:
                    del errors[next(iter(errors))]
                errors[line] = None
        elif not has_error or not re.search(r"\berror:[ \t]*\(", line, re.IGNORECASE):
            # 无诊断时也不要把方法声明中的 NSError 参数当成失败原因。
            tail.append(line)
    return "\n".join(errors or tail)[-900:] or "未收到可识别的错误诊断"


def command(args, *, cwd=None, timeout=90, stdin=None, log=None, env=None, check_stop=None):
    """以独立进程组运行，超时和取消时终止本次创建的子进程。绝不拼接 shell 命令。"""
    args = [str(x) for x in args]
    try:
        # start_new_session 让子进程成为新进程组的组长。下方 killpg 才能按它的 PID
        # 通知同组的后代一起退出，同时避开启动本命令的工作台进程组。
        child = subprocess.Popen(args, cwd=cwd, start_new_session=True, env=env,
                                 stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as error:
        raise Problem(f"找不到 {args[0]}，请检查安装和 PATH") from error
    try:
        if check_stop is None:
            out, err = child.communicate(stdin, timeout=timeout)
        else:
            # communicate 支持超时后继续读取。输入只传一次，持续排空两条管道，
            # 只在独立 Codex 子进程上启用。构建与安装保持原有超时和退出逻辑。
            deadline = time.monotonic() + timeout
            while True:
                try:
                    out, err = child.communicate(stdin, timeout=min(1, max(0, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise
                    stdin = None
                    check_stop()
    except BaseException as error:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGTERM)
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()
        # 在中途停止时 communicate 可能尚未读完或关闭管道，释放本次命令拥有的描述符。
        for pipe in (child.stdin, child.stdout, child.stderr):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()
        if isinstance(error, subprocess.TimeoutExpired):
            raise Problem(f"{Path(args[0]).name} 等待超时，未确认成功") from error
        raise
    if log:
        save_bytes(log, out + b"\n" + err)
    if child.returncode:
        # devicectl 的顶层 3002/10002 只指明安装或启动失败。优先提取嵌套原因，
        # 避免把设备上其他应用的标识符和个人路径转发给界面。
        streams = (out, err)
        if any(b"maximum number of installed apps using a free developer profile" in data for data in streams):
            raise Problem("设备上免费开发签名的 App 已达上限。请自行确认要保留的数据和应用，再重试安装。")
        if any(b"profile has not been explicitly trusted" in data for data in streams):
            raise Problem("系统拒绝启动。请在手机核对个人开发者信任、网络和签名，打开应用后点同步。")
        if any(re.search(rb"device is locked", data, re.IGNORECASE) for data in streams):
            raise Problem("请解锁所选手机并重新同步")
        # 从现有缓冲区逐行解码，避免另外复制完整日志并常驻几十万行字符串。
        lines = (line.decode(errors="replace") for data in streams for line in io.BytesIO(data))
        raise Problem(f"{Path(args[0]).name} 失败，" + _failure_summary(lines))
    return out.decode(errors="replace").strip()
