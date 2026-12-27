"""MCP 的项目、设备、偏好与维护入口。除本人确认 CLI，调用者已经获取 common.exclusive。"""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import time
from types import SimpleNamespace
import unicodedata

import common
import target
from common import Problem
from sends import Refused, require_command

# 只允许工具写自己的配置文件。Codex 客户端、系统后台项、更新器和遥测都不由此处控制。
_DEFAULTS = dict(reply_language="zh-Hans", reuse_conversation=True, agent="codex", model="",
                 connected=True, background_sync=False, automatic_updates=False, usage_statistics=False)
_CONFIG_KEYS = {"project", "scheme", "device", "platform", "team", "bundle"}
_SCOPE_KEYS = {"container", "target", "sourceRoot"}
_CONFIRM_FILE = "management-confirm.json"
_PREFS_FILE = "management-settings.json"


def _result(status, line, **body):
    return dict(status=status, state=status, line=line, **body)


def _text(value, title, limit=120):
    # TTY 确认文本中禁止控制符及换行。路径总是作为子进程独立参数，不拼进 shell。
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or not value.isprintable()):
        raise Problem(f"{title}需为 1 至 {limit} 个可打印字符")
    return value.strip()


def _local(file):
    """文件不存在是首次使用，文件损坏或意外重定向则必须停止，不能用默认值覆盖。"""
    path = common.HOME / file
    if path.is_symlink():
        raise Problem("拒绝通过链接访问 LoopLab 管理记录")
    value = common.read(path, {})
    if not isinstance(value, dict):
        raise Problem("无法解析 LoopLab 管理记录")
    return value


def _registry():
    registry = _local("registry.json")
    if registry.get("version", 1) != 1 or not isinstance(registry.get("apps", {}), dict):
        raise Problem("项目登记表版本或结构不受支持")
    registry.setdefault("version", 1)
    registry.setdefault("apps", {})
    return registry


def _check_config(config):
    # 全新工作台尚未选择过工程。仅允许精确的空白初值，不接受部分丢失或带未知字段的记录。
    if config == dict(project="", scheme="", bundle="", device="", platform="sim", team=""):
        return
    # 散列依赖完整配置。首次读取旧版六字段时不补默认值，否则原队列、安装历史都会换目录。
    if (not isinstance(config, dict) or not _CONFIG_KEYS <= config.keys() <= _CONFIG_KEYS | _SCOPE_KEYS
            or not all(isinstance(v, str) for v in config.values())
            or config["platform"] not in ("sim", "device")
            or not Path(config["project"]).is_absolute() or not config["scheme"]
            or not all(v.isprintable() for v in config.values())
            or any(not config[k].strip() for k in _SCOPE_KEYS & config.keys())):
        raise Problem("现有工程配置含有未知字段或内容不完整，未覆盖配置")
    # 登记表只做路径结构检查，允许查看暂时离线或已挪走的工程历史。
    # 重新选中时由 target.configure 核对实际路径、文件类型、Scheme 和可编辑范围。
    for key in ("container", "sourceRoot"):
        if key in config:
            path = Path(config[key])
            if not path.is_relative_to(config["project"]) or ".." in path.parts:
                raise Problem("构建容器和可编辑源码必须使用项目内的绝对路径")
            if key == "container":
                target.container_flag(path)
                if path.parent != Path(config["project"]):
                    raise Problem("构建容器与项目目录不匹配")


def remember(config, name=None):
    """将已验证的配置按稳定 ID 登记。写 selection 之前可先用此函数保存旧配置。"""
    _check_config(config)
    if not config["bundle"] or not config["device"]:
        return
    registry = _registry()
    key = common.storage(config).name
    previous = registry["apps"].get(key, {})
    if not isinstance(previous, dict) or previous.get("config", config) != config:
        raise Problem("登记表中的原记录不匹配，未覆盖")
    label = _text(name if name is not None else previous.get("name", config["scheme"]), "应用名称")
    registry["apps"][key] = {**previous, "name": label, "config": config}
    common.save(common.HOME / "registry.json", registry)


def apps():
    """兼容没有登记表的工作台，纯读取不触发迁移或设备访问。"""
    current = common.selection()
    entries = _registry()["apps"]
    if current.get("bundle") and current.get("device"):
        entries.setdefault(common.storage(current).name, dict(name=current["scheme"], config=current))
    result = []
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            raise Problem("项目登记表损坏")
        c = entry.get("config")
        _check_config(c)
        if key != common.storage(c).name or not c["device"] or not c["bundle"]:
            raise Problem("登记的应用标识与配置不一致")
        # 公开标识目标所需的字段，不将团队配置或私有队列返回给 MCP 调用者。
        scope = {k: c[k] for k in _SCOPE_KEYS if k in c}
        result.append(dict(id=key, name=_text(entry.get("name"), "应用名称"), selected=c == current,
                           projectPath=c["project"], scheme=c["scheme"], device=c["device"],
                           platform=c["platform"], bundle=c["bundle"], config=c, **scope))
    return sorted(result, key=lambda entry: (not entry["selected"], entry["name"], entry["id"]))


def _fold(value):
    # 同名冲突时让调用方 chooseApp，绝不把同名目录或设备列表的第一项当作用户选择。
    return "".join(c for c in unicodedata.normalize("NFD", value.strip().casefold())
                   if not unicodedata.combining(c))


def matches(bundle=""):
    """只进行规范化后的完整名称匹配。作用域 ID 可精确区分同 Bundle 的多份工程。"""
    items = apps()
    if not bundle:
        return [item for item in items if item["selected"]]
    key = _fold(_text(bundle, "应用", 4096))
    return [item for item in items if key in {
        _fold(s) for s in (item["id"], item["name"], item["bundle"], item["scheme"],
                           item.get("target", ""), item.get("container", ""), Path(item.get("container", "")).name,
                           item["projectPath"], Path(item["projectPath"]).name)}]


def preferences():
    prefs = _local(_PREFS_FILE)
    # 不把未知的私有配置从 MCP 返回给会话，也不在更新已知字段时清空它们。
    # 不能让字符串 "false" 被 Python 视为真，导致错误投递到已断开的会话。
    if any(type(prefs[k]) is not type(v) for k, v in _DEFAULTS.items() if k in prefs):
        raise Problem("偏好文件类型不正确，已停止自动投递")
    return {key: prefs.get(key, value) for key, value in _DEFAULTS.items()}


def _write_preferences(changes):
    prefs = _local(_PREFS_FILE)
    prefs.update(changes)
    common.save(common.HOME / _PREFS_FILE, prefs)


def _settings(args):
    changes = {}
    for key, default in _DEFAULTS.items():
        if key == "connected" or key not in args:
            continue
        value = args[key]
        if type(value) is not type(default):
            raise Problem(f"设置 {key} 的值类型不正确")
        if isinstance(value, str) and not (key == "model" and value == ""):
            value = _text(value, key)
        if key == "agent":
            if value.casefold() != "codex":
                return _result("unsupportedAgent", "当前工作台仅接入 Codex，未更换 Agent。")
            value = "codex"
        changes[key] = value
    if changes:
        require_command(args)
        _write_preferences(changes)
    message = "偏好已保存。" if changes else "已读取本机偏好。"
    message += "当前会话模型由 Codex 控制。登录期监听请在真机工作台单独启停，自动更新和统计上报尚未接通。"
    return _result("updated" if changes else "ok", message, settings=preferences(),
                   preferenceOnly=["model", "background_sync", "automatic_updates", "usage_statistics"])


def _doctor():
    """诊断只输出工具名、可用性与版本，不检查登录文件，不对设备发起安装。"""
    binaries = {name: bool(shutil.which(name)) for name in ("codex", "xcodebuild", "xcrun", "codesign")}
    versions = {}
    for tool, flag in (("codex", "--version"), ("xcodebuild", "-version")):
        if binaries[tool]:
            try:
                versions[tool] = common.command([tool, flag], timeout=10).splitlines()[0][:100]
            except (OSError, Problem, IndexError):
                binaries[tool] = False
    ok = all(binaries.values())
    return _result("ok" if ok else "needsAttention", "工具链可用。" if ok else "部分工具不可用，请检查 Xcode 和 Codex CLI。",
                   available=binaries, versions=versions, selected=bool(common.selection().get("device")),
                   connected=preferences()["connected"], authenticationChecked=False)


def _agent(args, q):
    action = args.get("action", "status")
    if _text(args.get("agent", "codex"), "Agent").casefold() != "codex":
        return _result("unsupportedAgent", "当前工作台只支持 Codex。")
    if action not in ("status", "connect", "repair", "disconnect"):
        raise Problem("未知的 Agent 操作")
    if action != "status":
        require_command(args)
        _idle(q)
        if action != "disconnect" and not _doctor()["available"]["codex"]:
            return _result("unavailable", "未检测到可用的 Codex CLI，未更新本地连接。")
        # 只控制此工作台的消息投递。修复即重新检查可执行文件、恢复投递许可。
        _write_preferences({"connected": action != "disconnect"})
    connected = preferences()["connected"]
    return _result("ok", ("已允许" if connected else "已暂停") + "此工作台投递给 Codex。未修改全局集成。",
                   agent="codex", connected=connected, cliAvailable=bool(shutil.which("codex")))


def in_flight(data, *, leaving=False):
    # 任何工程有执行者时都不允许切换。未领取或未同步的条目只阻止离开它的来源，
    # 否则旧版遗留的离线工程将无法重新选中，也无法补传。
    m = data.get("mcp", {})
    stages = ("working", "stopping", "building", "waiting") + (("sent",) if leaving else ())
    return bool(m.get("active") or (leaving and m.get("syncError")) or any(
        row["report"]["state"] in stages for row in data.get("items", {}).values() if not row.get("archived")))


def _idle(q, *, switching=False):
    """应用切换和清理还可能影响另一个登记项，必须核对同一数据根的所有队列。"""
    def busy(data, selected):
        mcp = data.get("mcp", {})
        # 监听器即使没有活动批次也仍绑定旧配置。终端确认后重入时 q 为空，必须重查磁盘。
        if switching and selected and mcp.get("native"):
            raise Refused("busy", "请先在工作台停止并解绑专用会话，再切换项目、设备或移除当前登记")
        return in_flight(data, leaving=switching and selected)
    if (q and busy(q.data, True)) or any(
            busy(common.read(common.storage(app["config"]) / "queue.json", {}), app["selected"])
            for app in apps()):
        raise Refused("busy", "还有活动批次或尚未完成复拍，请结束后再修改项目、设备或缓存")


def _public(entries):
    return [{k: v for k, v in entry.items() if k != "config"} for entry in entries]


def _prepare(name, args, description, confirmed):
    """高风险请求仅产生待确认记录。不能从 MCP 参数传入确认位，旧记录也不能跨目标重放。"""
    if confirmed:
        if description != confirmed["description"]:
            raise Problem("操作对象已变化，请重新发起请求")
        return None
    task = dict(id=common.identifier(), tool=name, args=args, description=description,
                selection=common.selection(), apps=apps(), created=time.time())
    common.save(common.HOME / _CONFIRM_FILE, task)
    command = " ".join(shlex.quote(x) for x in ["env", f"LOOPLAB_DATA={common.HOME}", "/usr/bin/python3",
                                               str(Path(__file__).resolve()), "confirm", task["id"]])
    return _result("requiresConfirmation", f"{description}。请本人在终端运行 {command}，再核对并确认。",
                   requiresConfirmation=True, command=command)


def _bytes(path):
    """只统计实际文件，不跟随符号链接，也不读取图片或构建产物内容。"""
    total = 0
    for directory, _, files in os.walk(path, followlinks=False):
        for name in files:
            item = Path(directory) / name
            try:
                if not item.is_symlink():
                    total += item.stat().st_size
            except FileNotFoundError:
                pass  # Xcode 在诊断扫描期间可能收回临时文件。
    return total


def _storage(args, q, entry, confirmed):
    action = args.get("action", "status")
    if action not in ("status", "clean"):
        raise Problem("未知的存储操作")
    root = common.storage(entry["config"])
    cache = root / "DD"
    if root.is_symlink() or cache.is_symlink() or cache.resolve() != cache:
        raise Problem("拒绝通过链接访问构建缓存")
    if action == "clean":
        require_command(args)
        _idle(q)
        prompt = _prepare("quare_storage", args, f"仅清理 {entry['name']} 可再生的构建缓存 {cache}", confirmed)
        if prompt:
            return prompt
        # 永远不接收相对路径、目录通配符或客户端提供的清理路径。
        if cache.is_dir():
            shutil.rmtree(cache)
    return _result("ok", "已清理此副本的构建缓存。" if action == "clean" else "已统计当前副本的本地用量。",
                   totalBytes=_bytes(root), buildCacheBytes=_bytes(cache))


def _configure(name, args, source, confirmed):
    """把应用登记、切换 Scheme、设备选择统一收敛到 target.configure 的真实工程校验。"""
    current = common.selection()
    _check_config(current)
    adding = name == "quare_app_add"
    path = source.get("container", source["project"])
    scheme = source["scheme"]
    if adding:
        folder = Path(_text(args.get("path"), "工程路径", 4096))
        if not folder.is_absolute() or not folder.is_dir() or folder.is_symlink():
            raise Problem("请选择现有项目目录、.xcodeproj 或 .xcworkspace 的绝对路径")
        # 同目录可能有工作区和多份工程，显式容器决不能被截断为父目录后再次猜测。
        path = str(folder.resolve())
        project = folder if folder.suffix in (".xcodeproj", ".xcworkspace") else target.project_file({"project": path})
        scheme = args.get("scheme", project.stem)
    elif args.get("action") == "scheme":
        scheme = args.get("scheme")
    scheme = _text(scheme, "Scheme", 256)
    if adding or args.get("action") == "scheme":
        # 新 Scheme 可能启动完全不同的应用。即使两个 Target 同名也须重新解析源码目录。
        app_target = _text(args["target"], "应用 Target", 256) if "target" in args else ""
        source_root = _text(args["source_root"], "可编辑源码目录", 4096) if "source_root" in args else ""
        if source_root and not Path(source_root).is_absolute():
            raise Problem("请提供可编辑源码目录的绝对路径")
    else:
        # 切换设备和重新选中登记项只能沿用之前授权的编辑范围。
        app_target = source.get("target", "")
        source_root = source.get("sourceRoot", "")
    # 设备只按 ID 选择。相同设备上的不同工程可能属于完全不同的签名团队。
    device = args.get("device", source["device"])
    if not device:
        return _result("chooseDevice", "请先指定设备，再登记工程。")
    options = [d for d in target.devices() if d["id"] == device
               and ("platform" not in args or d["platform"] == args["platform"])]
    if len(options) != 1:
        return _result("chooseDevice", "请使用设备列表中的可用设备 ID。")
    platform = options[0]["platform"]
    # 仅在用户明确选择一条现有登记时保留该记录的完整身份。新工程不继承当前窗口的团队。
    existing = name == "quare_app_manage" and args.get("action") == "select" and device == source["device"]
    team = args.get("team", source["team"] if existing else "") if platform == "device" else ""
    if team:
        team = _text(team, "开发团队 ID", 10).upper()
    selected = SimpleNamespace(project=path, scheme=scheme, device=device, platform=platform, team=team,
                               target=app_target, source_root=source_root)
    # 未显式填写时，确认文本必须展示真实解析出的团队。终端确认时会重入并重新校验。
    detected = target.configure(selected) if platform == "device" and not team else None
    if detected:
        team = detected["team"]
    if current["device"] and (device, platform, team) != (current["device"], current["platform"], current["team"]):
        prompt = _prepare(name, args, f"将 {path} 下的 {scheme}（目标 {app_target or '自动解析'}，"
                          f"源码 {source_root or '自动解析'}）切换至 {device}，开发团队 {team or '模拟器'}", confirmed)
        if prompt:
            return prompt
    c = detected or target.configure(selected)
    _check_config(c)
    # 显式指定过的 Target 或编辑范围不可静默丢弃。
    if ((app_target and c.get("target") != app_target)
            or (source_root and c.get("sourceRoot") != str(Path(source_root)))):
        raise Problem("未能核对指定的应用 Target 或可编辑源码目录")
    if name == "quare_device_select":
        # 工程可按 SDK 配置不同的 Bundle ID。换设备只授权同一应用，不能借此改装另一应用。
        if source["bundle"] and c["bundle"] != source["bundle"]:
            raise Problem("切换设备后 Bundle ID 与原应用不符，请为新应用单独登记")
        if any(c.get(k) != source[k] for k in _SCOPE_KEYS & source.keys()):
            raise Problem("切换设备时项目范围发生变化，请重新登记")
    if name == "quare_app_manage" and args.get("action") == "select":
        # 新解析器可能为旧配置算出额外字段。核对登记时的每个值，保留原配置以定位历史。
        if any(c.get(k) != v for k, v in source.items()):
            raise Problem("项目标识或可编辑范围已变化，需重新登记后选择")
        c = source
    # 先完整校验名称，避免后续参数失败时意外改变原登记表。
    label = _text(args["name"], "应用名称") if adding and "name" in args else None
    remember(current)
    remember(c, label)
    common.save(common.CONFIG, c)
    return _result("selected", "已登记并选中项目和设备，未安装或启动应用。", app=_public(matches())[0])


def _dispatch(name, args, q, confirmed=None):
    if name == "quare_devices":
        return _result("ok", "已列出可用设备。", devices=target.devices(), selected=common.selection()["device"])
    if name == "quare_settings":
        return _settings(args)
    if name == "quare_doctor":
        return _doctor()
    if name == "quare_agent":
        return _agent(args, q)
    if name not in ("quare_app_add", "quare_app_manage", "quare_device_select", "quare_storage"):
        raise Problem("未知的项目管理工具")
    if name == "quare_device_select" and not args.get("device"):
        raise Problem("请选择设备 ID")
    if name != "quare_storage":
        require_command(args)
        if name == "quare_app_manage" and args.get("action") != "scheme" and {"target", "source_root"} & args.keys():
            raise Problem("仅切换 Scheme 时可重新指定应用 Target 和可编辑源码目录")
        # 移除历史登记不会切走当前工程，需等到唯一匹配后再判定是否影响监听范围。
        if name != "quare_app_manage" or args.get("action") != "remove":
            _idle(q, switching=name != "quare_app_manage" or args.get("action") != "rename")
    if name == "quare_app_add":
        return _configure(name, args, common.selection(), confirmed)
    choices = matches(args.get("bundle"))
    if not choices and name == "quare_device_select" and not args.get("bundle"):
        return _configure(name, args, common.selection(), confirmed)
    if len(choices) != 1:
        if name == "quare_storage" and not args.get("bundle") and not choices and args.get("action", "status") == "status":
            return _result("ok", "当前未选中项目。", totalBytes=_bytes(common.HOME), buildCacheBytes=0)
        return _result("chooseApp", "请指定唯一的应用或登记 ID。", apps=_public(choices or apps()))
    entry = choices[0]
    c = entry["config"]
    if name == "quare_storage":
        return _storage(args, q, entry, confirmed)
    if name == "quare_device_select":
        return _configure(name, args, c, confirmed)

    action = args.get("action")
    if action in ("scheme", "select"):
        return _configure(name, args, c, confirmed)
    if action == "rename":
        remember(c, _text(args.get("name"), "应用名称"))
        return _result("renamed", "已更新工作台中的显示名称。", app=_public(matches(entry["id"]))[0])
    if action != "remove":
        raise Problem("未知的应用管理操作")
    _idle(q, switching=entry["selected"])
    # MCP 也不能绕过目录中对离线待补传、已绑定工程的保护。
    registered = common.read(common.storage(c) / "queue.json", {})
    if in_flight(registered, leaving=True) or registered.get("mcp", {}).get("bound"):
        raise Refused("busy", "请先完成当前任务、同步和解绑，再移除登记")
    prompt = _prepare(name, args, f"移除 {entry['name']} 的登记，项目为 {entry['projectPath']}，设备为 {entry['device']}", confirmed)
    if prompt:
        return prompt
    # 只撤销登记；设备、历史、源码和相关归档均原样保留。取消选中后不猜测替代项目。
    registry = _registry()
    registry["apps"].pop(entry["id"], None)
    common.save(common.HOME / "registry.json", registry)
    if entry["selected"]:
        common.save(common.CONFIG, dict(c, device="", platform="sim", team="", bundle=""))
    return _result("removed", "已移除登记，应用、历史和源码均保留。")


def manage(name, args, session, q):
    """公开 MCP 入口不接收任何形式的自动确认，session 也不能用作本人批准。"""
    return _dispatch(name, args, q)


def confirm(request_id):
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or not common.valid_id(request_id):
        raise Problem("需要本人在交互式终端确认")
    # 等待输入时不持有跨进程锁，避免用户看到确认提示后造成设备同步停滞。
    task = _local(_CONFIRM_FILE)
    if task.get("id") != request_id or not 0 <= time.time() - task["created"] < 300:
        raise Problem("确认请求已过期或被后续操作替换")
    print(json.dumps(task["description"], ensure_ascii=False))
    agreed = input("确认执行请键入「确认」，其余输入均取消：").strip() == "确认"
    with common.exclusive():
        if _local(_CONFIRM_FILE) != task:
            raise Problem("确认请求已被替换，未执行任何操作")
        (common.HOME / _CONFIRM_FILE).unlink()
        if not agreed:
            return _result("cancelled", "已取消。")
        if (common.selection() != task["selection"] or apps() != task["apps"]
                or not 0 <= time.time() - task["created"] < 300):
            raise Problem("项目、设备或有效期已变化，请重新请求")
        return _dispatch(task["tool"], task["args"], None, task)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="在本人终端确认 LoopLab 管理操作")
    parser.add_argument("command", choices=["confirm"])
    parser.add_argument("request_id")
    options = parser.parse_args()
    try:
        print(confirm(options.request_id)["line"])
    except (OSError, ValueError, KeyError, Problem, EOFError, KeyboardInterrupt) as error:
        print(str(error) or "操作取消", file=sys.stderr)
        sys.exit(3 if not sys.stdin.isatty() else 1)
