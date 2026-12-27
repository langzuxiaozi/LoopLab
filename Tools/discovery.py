"""工作台的只读识别。返回可确认的前缀，在第一个有歧义的字段停下，不落盘登记。"""
import json
import os
from pathlib import Path
import tempfile

import business_graph
import common
from common import Problem
from discovery_index import Index, PreviewCache
import management
import source_scope
import target
import xcode


def _preferred(entries, key, choices, args):
    """当前设备的登记优先。其他设备只能提供同一平台的一致选择，绝不按列表顺序猜测。"""
    valid = [row for row in entries if row["config"].get(key) in choices]
    same = [row for row in valid if row["config"]["device"] == args.device]
    active = [row for row in same if row["selected"]]
    values = {row["config"][key] for row in active or same or valid}
    return next(iter(values)) if len(values) == 1 else ""


def _step(args, stage, label):
    """进度独立于标准输出的最终 JSON。仅工作台或显式请求进度的 CLI 接收。"""
    if getattr(args, "progress", False):
        import sys
        print("LLSTEP " + str(stage) + " " + " ".join(label.split())[:150], file=sys.stderr, flush=True)


def _products(config, folder):
    """每个 Scheme 最多查询一次。只保留最终设置中的 iOS App，沿用实际交付的校验规则。"""
    rows = xcode.settings_rows(config, derived=folder)
    apps = {}
    failures = []
    for row in rows:
        b = row.get("buildSettings", {})
        name = b.get("TARGET_NAME")
        if not name or b.get("PRODUCT_TYPE") != xcode.APP or b.get("WRAPPER_EXTENSION") != "app":
            continue
        try:
            apps[name] = xcode.app_settings(rows, dict(config, target=name))
        except Problem as error:
            failures.append(error)
    if not apps and failures:
        raise failures[0]
    return apps


def _select_product(result, config, entries, args, index):
    """先复查同一容器的历史 App。命中时只查一个 Scheme，失效时重新筛选全部候选。"""
    cache = PreviewCache(index, args)
    explicit = (args.scheme or "").strip()
    if explicit.startswith("-"):
        raise Problem("请指定正确的 App Scheme")
    if explicit:
        names = [explicit]
    elif index.complete:
        names = sorted(index.schemes)
    elif cache.data.get("names"):
        names = cache.data["names"]
    else:
        _step(args, 2, "正在向 Xcode 读取可用方案")
        names = index.fallback()
        if len(names) > 1:
            cache.store(names)
    if not names:
        raise Problem("未找到应用 Scheme，请检查工程入口或在高级设置中指定 Scheme")

    previous = _preferred(entries, "scheme", names, args)
    def matches(scheme, apps):
        # 比较完整产品身份。工程中可以存在同名 Target，也可能按平台切换包名。
        return [row for row in entries if row["config"]["scheme"] == scheme and
                apps.get(row["config"].get("target"), {}).get("PRODUCT_BUNDLE_IDENTIFIER")
                == row["config"]["bundle"]]

    # 已确认有多个应用方案时直接显示选择器。无法静态分类的大工作区也不逐个启动 Xcode。
    # 旧工程元数据不足时只对小列表做兼容探测，失败的候选仍保留给用户核对。
    def choose_scheme():
        result["schemes"] = names
        if not index.apps:
            result["notice"] = "无法从工程文件确认唯一应用，请选择要运行的 Scheme。"

    choose_first = len(names) > 1 and (bool(index.apps) or len(names) > 3)
    if choose_first and not previous:
        return choose_scheme()
    available, failed = {}, {}
    # 同一次预览共用独立的 DerivedData。切换工程取消请求时不会与旧查询竞争同一缓存。
    with tempfile.TemporaryDirectory(prefix="looplab-discover-") as folder:
        for number, scheme in enumerate(sorted(names, key=lambda name: name != previous), 1):
            if choose_first and scheme != previous:
                return choose_scheme()
            try:
                if cache.data.get("scheme") == scheme:
                    _step(args, 3, "工程配置未变化，正在读取已缓存的产品")
                    apps = cache.data["products"]
                    result["cached"] = True
                else:
                    _step(args, 3, f"正在核对 {scheme} 的 Debug 设置（{number}/{len(names)}）")
                    apps = _products(dict(config, scheme=scheme), Path(folder))
                    # 手动方案不能替代自动枚举列表。只有静态候选完整时才可共用列表。
                    cache.store(cache.data.get("names", []) if explicit else names, scheme, apps)
            except Problem as error:
                failed[scheme] = str(error)
                continue
            if args.target and not explicit and args.target not in apps:
                continue
            if not apps:
                continue
            available[scheme] = apps
            # 历史方案同名但产品已经更换时，不携带旧 Target、目录或团队。
            if scheme == previous and matches(scheme, apps):
                result["history"] = True
                break

    # 查询失败不能算作“已排除”。存在未能确认的其他方案时让用户明确选择。
    result["schemes"] = sorted(set(available) | set(failed))
    if len(result["schemes"]) > 1:
        if failed:
            result["notice"] = "部分方案未能读取构建设置，请选定要使用的 Scheme。"
        return None
    if not available:
        raise Problem(next(iter(failed.values()), "未发现适用于这台设备的 Debug 应用，请检查工程或 Scheme"))
    scheme, apps = next(iter(available.items()))
    config["scheme"] = result["scheme"] = scheme
    if result["history"]:
        # 自动命中后仍允许从高级设置切换其他方案，真正切换时再检查对应产品。
        result["schemes"] = names
    result["targets"] = sorted(apps)
    history = matches(scheme, apps)
    name = args.target.strip() or _preferred(history, "target", apps, args)
    if not name and len(apps) == 1:
        name = next(iter(apps))
    if not name:
        return None
    if name not in apps:
        raise Problem("该 Scheme 不包含指定的可运行 App Target，请重新选择")
    config["target"] = result["target"] = name
    config["bundle"] = result["bundle"] = apps[name]["PRODUCT_BUNDLE_IDENTIFIER"]
    return apps[name], [row for row in history if row["config"].get("target") == name]


def _source(result, config, settings, entries, args, index):
    """从编译成员的公共目录推断宿主范围。多目录工程由已有目标清单隔离其他产品。"""
    base = Path(config["project"])
    project = Path(settings.get("PROJECT_FILE_PATH", ""))
    if not project.is_relative_to(base) or project.suffix != ".xcodeproj" or project.resolve() != project:
        raise Problem("应用工程不在所选容器目录内，无法确定可编辑范围")
    manual = args.source_root.strip()
    folder = base / Path(manual).expanduser() if manual else base
    common.edit_root(dict(config, sourceRoot=str(folder)), registering=True)
    try:
        # 默认只需要宿主的编译文件。优先复用已读的 PBX，避免为预览执行 Swift 包清单、
        # 展开 Pods 工程。跨组件的历史选择和手填路径仍须有完整依赖图证明。
        host = index.projects.get(project)
        app = []
        if host:
            selected = host.application(config["target"])
            files = host.members(selected, folder, bridging=settings.get("SWIFT_OBJC_BRIDGING_HEADER"))
            for tid in host.targets.keys() - host.reachable([selected]):
                files.difference_update(host.members(tid, folder, other=True))
            if files:
                verified = source_scope.Sources(folder, mixed=True, members={p.relative_to(folder) for p in files})
                app = [folder / p for p in verified if p.suffix in (".swift", ".m")]
        members = app
        if not app or (not manual and any(
                row["config"].get("sourceRoot") and not any(p.is_relative_to(row["config"]["sourceRoot"]) for p in app)
                for row in entries)):
            _step(args, 4, "正在核对本地组件与依赖清单")
            graph = business_graph.BusinessGraph(base, folder).resolve(project, settings)
            members = [folder / p for p in graph["files"] if p.endswith((".swift", ".m"))]
            app = [folder / p for p in graph["appFiles"] if p.endswith((".swift", ".m"))]
    except (KeyError, TypeError, ValueError, OSError) as error:
        raise Problem("无法核对 App 的编译成员，请检查工程与本地依赖") from error
    if manual:
        result["sourceRoot"] = str(folder)
        return

    # 同一产品允许保留曾经明确选择的子目录或本地组件。目录存在还不够，
    # 必须仍包含至少一个可归属的编译文件，不能在目录失效后静默扩大权限。
    roots = set()
    for row in entries:
        old = row["config"].get("sourceRoot")
        if old and any(file.is_relative_to(old) for file in members):
            roots.add(old)
    remembered = _preferred(entries, "sourceRoot", roots, args)
    if remembered:
        result.update(sourceRoot=remembered, history=True)
        return
    suggested = os.path.commonpath([file.parent for file in app]) if app else ""
    if roots or any(row["config"].get("sourceRoot") for row in entries) or not suggested:
        # 无法自动选择时列出已验证的路径；没有宿主文件时只提供确有源文件的组件目录。
        if suggested:
            roots.add(suggested)
        else:
            roots.update(str(p.parent) for p in members)
        result["sourceRoots"] = sorted(roots)
        result["notice"] = "原范围已变化或存在多个可编辑范围，请确认本次使用的目录。"
        return
    result["sourceRoot"] = suggested


def discover(args):
    """仅使用经登记的本地历史。没有选择时绝不启动设备、保存配置或申请签名。"""
    _step(args, 1, "正在读取构建入口与历史登记")
    containers = [str(path) for path in xcode.containers({"project": args.project})]
    result = dict(containers=containers, container="", schemes=[], scheme="", targets=[], target="",
                  sourceRoots=[], sourceRoot="", bundle="", history=False, cached=False, notice="", signing=None)
    entries = [row for row in management.apps() if row["config"].get("container") in containers
               and row["config"]["platform"] == args.platform]
    container = containers[0] if len(containers) == 1 else _preferred(entries, "container", containers, args)
    if not container:
        return result
    unresolved = result.copy()
    result["container"] = container
    entries = [row for row in entries if row["config"]["container"] == container]
    config = dict(project=str(Path(container).parent), container=container, platform=args.platform,
                  device=args.device, team="", target="")
    _step(args, 2, "正在解析工作区、App Target 与 Scheme")
    index = Index(Path(container))
    try:
        product = _select_product(result, config, entries, args, index)
    except Problem:
        # 目录有多个入口，历史工作区无法读取时仍允许选择另一份工程。
        if len(containers) > 1:
            return unresolved
        raise
    if len(containers) > 1 and not result["history"]:
        return unresolved
    if product is not None:
        settings, history = product
        _step(args, 4, "正在核对 " + config["target"] + " 的可编辑目录")
        _source(result, config, settings, history, args, index)
        _step(args, 5, "正在核对签名团队" if args.platform == "device" else "正在汇总模拟器配置")
        if args.platform == "device":
            result["signing"] = target._signing(config, settings)
    return result


def fill_selection(args):
    """没有窗口时使用相同的只读识别，再把已确认的精确产品交给保存流程重新检查。"""
    result = discover(args)
    for key, options, flag in (("container", "containers", "--project"), ("scheme", "schemes", "--scheme"),
                               ("target", "targets", "--target"), ("sourceRoot", "sourceRoots", "--source-root")):
        if not result[key]:
            raise Problem("请用 " + flag + " 选择其中一项，候选为 " + "、".join(result[options]))
    args.project = result["container"]
    args.scheme, args.target = result["scheme"], result["target"]
    args.source_root, args.expected_bundle = result["sourceRoot"], result["bundle"]
    if result["signing"]:
        args.expected_signing = json.dumps([args.target, args.expected_bundle, result["signing"]["team"]])
