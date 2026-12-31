"""显式绑定一份 Swift App 工程与一台来源设备，无全局 Xcode 配置修改。"""
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import stat
import tempfile
import time
import instrument
from operation_log import measure
from xml.parsers.expat import ExpatError

from common import ROOT, HOME, Problem, command, identifier, read, save, save_bytes, status, storage, valid_id

CONTAINER = "Library/Application Support/LoopLab/v1"


from xcode import app_settings, project_file, container_flag, settings, build_args, scoped_overrides, pin_source


def devices():
    result = []
    sims = json.loads(command(["xcrun", "simctl", "list", "devices", "available", "-j"]))
    for runtime, candidates in sims["devices"].items():
        if ".iOS-" not in runtime:
            continue
        for d in candidates:
            if d["state"] == "Booted":
                result.append(dict(platform="sim", name=d["name"], id=d["udid"]))
    # 部分版本没有 devicectl 的标准输出 JSON 接口，用临时输出文件兼容。
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "devices.json"
        try:
            command(["xcrun", "devicectl", "list", "devices", "--timeout", "10", "-j", path])
        except Problem:
            if not result:
                raise
            return result
        for device in read(path)["result"]["devices"]:
            hw, props, conn = (device[k] for k in
                               ("hardwareProperties", "deviceProperties", "connectionProperties"))
            if (hw.get("reality") == "physical" and hw.get("deviceType") == "iPhone"
                    and props.get("developerModeStatus") == "enabled"
                    and conn.get("pairingState") == "paired" and conn.get("tunnelState") != "unavailable"):
                result.append(dict(platform="device", name=props["name"], id=hw["udid"]))
    return result


def _build_selection(args):
    """预览与保存都先询问 Xcode 原始设置，不把上一个工程或用户手填的团队带入查询。"""
    path = project_file({"project": args.project})
    c = dict(project=str(path.parent), scheme=args.scheme, device=args.device, platform=args.platform,
             team="")
    c.update(container=str(path), target=(getattr(args,"target","") or "").strip())
    if not args.scheme.strip() or args.scheme.startswith("-"):
        raise Problem("请指定正确的 App Scheme")
    b = settings(c)
    c["bundle"] = b["PRODUCT_BUNDLE_IDENTIFIER"]
    c["target"] = b["TARGET_NAME"]
    return c, b


def _signing(c, b):
    """仅对已由 app_settings 确认的真机 App 做判断。不能拿其他 Target 或依赖的团队补空。"""
    raw = b.get("DEVELOPMENT_TEAM") or ""
    if not isinstance(raw, str):
        raise Problem("Xcode 返回的开发团队格式异常")
    team = raw.strip()
    fields = dict(target=c["target"], bundle=c["bundle"])
    if re.fullmatch(r"[A-Z0-9]{10}", team):
        return dict(**fields, team=team, source="target", candidates=[])

    # 登记表内保留完整的原容器、Scheme、产品、团队和设备。换手机不改变签名目标，
    # 但不同工作区、同名 Target、不同包名以及缺少目标信息的旧配置都不能自动借用。
    import management
    keys = ("project", "container", "scheme", "target", "bundle")
    history = sorted({old["team"] for item in management.apps()
                      for old in [item["config"]] if old["platform"] == "device"
                      and all(old.get(k) == c[k] for k in keys)
                      and re.fullmatch(r"[A-Z0-9]{10}", old["team"])})
    if not team and len(history) == 1:
        return dict(**fields, team=history[0], source="history", candidates=[])
    # 变量未展开、值非法与真正未配置需要区分，前两种情况须由人核对。
    return dict(**fields, team="", source="invalid" if team else "choose", candidates=history)


def signing_info(args):
    """只读预览。无需创建队列、登记工程或请求 Xcode 更新开发描述文件。"""
    c, b = _build_selection(args)
    return _signing(c, b)


def configure(args):
    if not any(row["platform"] == args.platform and row["id"] == args.device for row in devices()):
        raise Problem("目标不可用，请先启动模拟器或信任真机并开启开发者模式")
    c, b = _build_selection(args)
    # 模拟器不经过签名校验，也要防止预览后同名 Target 被替换成另一产品。
    expected_bundle = getattr(args, "expected_bundle", None)
    if expected_bundle is not None and (expected_bundle != c["bundle"] or not args.source_root):
        raise Problem("应用标识或可编辑范围已变化，请重新识别工程")
    if c["platform"] == "device":
        explicit = getattr(args, "team", "").strip().upper()
        expected = getattr(args, "expected_signing", None)
        # 保存前使用同一次 Xcode 查询重新解析，防止确认窗口停留期间 Target、包或团队变化。
        # CLI 的 --team 是显式选择，未传时与工作台采用完全一致的优先级。
        if expected is not None or not explicit:
            info = _signing(c, b)
            if expected is not None and json.loads(expected) != [c["target"], c["bundle"], info["team"]]:
                raise Problem("App Target、包名或签名团队已变化，请重新读取后确认")
            c["team"] = explicit or info["team"]
        else:
            c["team"] = explicit
        if not re.fullmatch(r"[A-Z0-9]{10}", c["team"]):
            raise Problem("无法确定唯一的开发团队，请在工作台选择，或用 --team 指定 10 位 Team ID")
    # 团队也是队列身份的一部分。确定后再校验源码和写入可选的混编目标清单。
    registering = bool(getattr(args,"inspect_target",False) or getattr(args,"context_profile",None))
    pin_source(c, getattr(args, "source_root", "") or "", registering=registering,
               build_settings=b, spec=getattr(args, "context_profile", None),
               discovered=expected_bundle is not None)
    return c


class Target:
    """传输的两端分别拥有独立目录，任何一方都不覆盖另一方的标注原件。"""
    def __init__(self, config):
        self.c = config
        self.udid = config["device"]
        self.bundle = config["bundle"]
        self.sim = config["platform"] == "sim"
        self.root = storage(config)
        self.local = self.root / "captures"
        if not self.udid or not self.bundle:
            raise Problem("请先选择设备和项目")

    def _device(self, args, timeout=45):
        # launch 后面的第一个位置参数是 Bundle ID，此后的参数会原样传给 App。
        # 所以设备和超时选项必须紧跟二级子命令，不能放在 Bundle ID 之后。
        return command(["xcrun", "devicectl", "device", *args[:2], "--device", self.udid,
                        "--timeout", str(timeout), *args[2:]], timeout=timeout + 5)

    def _copy(self, direction, source, destination):
        return self._device(["copy", direction, "--domain-type", "appDataContainer",
                             "--domain-identifier", self.bundle, "--source", source,
                             "--destination", destination])

    def container(self):
        path = command(["xcrun", "simctl", "get_app_container", self.udid, self.bundle, "data"])
        if not path or not Path(path).is_dir():
            raise Problem("未发现安装好的测试应用")
        directory = Path(path) / CONTAINER
        if not str(directory.resolve()).startswith(str(Path(path).resolve()) + "/"):
            raise Problem("拒绝访问应用数据容器之外的路径")
        return directory

    def pull(self):
        """仅导入协议规定的文件；符号链接、越界文件和未完成附件不会成为可发送材料。"""
        self.local.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root) as work:
            attempt = read(self.root / "attempt.json", {})
            if not self.sim and attempt.get("identity"):
                import transfer
                return transfer.pull(self, attempt, CONTAINER, Path(work))
            if self.sim:
                source = self.container() / "out"
            else:
                source = Path(work) / "out"
                self._copy("from", CONTAINER + "/out", source)
            if not source.is_dir() or source.is_symlink():
                raise Problem("未发现标注目录，请先安装并打开开发副本")
            ready = source / "ready.txt"
            if not ready.is_file() or ready.is_symlink() or ready.stat().st_size > 128:
                raise Problem("当前应用还未返回启动回执，请在设备上打开后再同步")
            for file in source.iterdir():
                if file.is_symlink() or not file.is_file():
                    continue
                if (file.name != "ready.txt" and not re.fullmatch(r"[A-Fa-f0-9-]{36}\.(?:send|trash)\.json", file.name)
                        and not re.fullmatch(
                        r"[A-Fa-f0-9-]{36}(?:\.(?:base|crop|\d+\.(?:after|decision|match)))?\.(?:json|png)", file.name)):
                    continue
                dst = self.local / file.name
                size = file.stat().st_size
                if size > (24 * 1024 * 1024 if file.suffix == ".png" else 512 * 1024):
                    raise Problem("标注文件超过接收限制")
                if file.suffix == ".png" and dst.exists() and dst.stat().st_size == size:
                    continue
                data = file.read_bytes()
                if file.suffix == ".png" and not data.endswith(b'IEND\xaeB`\x82'):
                    continue
                if file.suffix == ".json":
                    try:
                        json.loads(data)
                    except (ValueError, UnicodeError):
                        continue
                save_bytes(dst, data)

    def confirm_boot(self):
        """允许用户解锁和信任开发签名后手动首次启动，下一次同步恢复之前的尝试。
        不接受仅存在于 Mac 的构建记录，必须看到设备发出的匹配 ID。
        """
        ready = self.local / "ready.txt"
        active = read(self.root / "installed.json", {})
        attempt = read(self.root / "attempt.json", {})
        booted = ready.read_text().strip() if ready.is_file() else None
        if (not valid_id(booted) or attempt.get("id") != booted
                or attempt.get("target") != self.udid or attempt.get("bundle") != self.bundle):
            return None
        if attempt.get("identity"):
            ledger = read(self.root / "transfer.json", {})
            if ledger.get("build") != booted or ledger.get("identity") != attempt["identity"]:
                return None
        # installed.json 跟随最新启动的安装，receipts 则按安装号保留历史。新包覆盖旧包后，
        # Queue.sync 仍要查旧回执，才能确定手机上保留的标注确实来自当前工程和设备。
        if active.get("id") != booted:
            save(self.root / "receipts" / (booted + ".json"), attempt)
            save(self.root / "installed.json", attempt)
            status("开发副本启动已确认")
        return attempt

    def push(self, reports, force=False):
        folder = self.root / "in"
        folder.mkdir(exist_ok=True, parents=True)
        sent = read(self.root / "sent.json", {})
        changed = force
        delta = []
        base = self.container() / "in" if self.sim else None
        for report in reports:
            path = folder / (report["id"] + ".json")
            if sent.get(report["id"]) != report or force:
                save(path, report)
                delta.append(path)
                if self.sim:
                    if base.is_symlink():
                        raise Problem("设备同步目录不能为链接")
                    save(base / path.name, report)
                changed = True
        if changed and reports:
            if not self.sim:
                if read(self.root / "installed.json", {}).get("identity"):
                    # 只推送变更的报告。中断时 sent 保持旧值，重发同名快照不会创建新轮次。
                    for path in delta:
                        self._copy("to", path, CONTAINER + "/in/" + path.name)
                else:
                    self._copy("to", folder, CONTAINER + "/in")
            save(self.root / "sent.json", {r["id"]: r for r in reports})

    def launch(self, app, route=""):
        if self.sim:
            command(["xcrun", "simctl", "install", self.udid, app])
        else:
            self._device(["install", "app", app], timeout=120)
        self._open(route)

    def _open(self, route):
        # 与安装分离。传入普通位置参数，不执行 shell、URL 或触摸操作。
        extra = [route] if route else []
        if self.sim:
            command(["xcrun", "simctl", "launch", "--terminate-running-process", self.udid, self.bundle, *extra])
        else:
            self._device(["process", "launch", "--terminate-existing", self.bundle, *extra])

    def _address(self, browse, viewport_id):
        # 未登记业务入口的 App 只接收标注 UUID。真实的页签和位置留在原 App 的本地票据里。
        if not browse and valid_id(viewport_id):
            return "looplab-viewport=" + viewport_id
        return instrument.resume_argument(self.c, browse)

    def reopen(self, build, browse, viewport_id=None):
        """按已核验的安装打开后续页面。不编译、不安装、不覆盖原来的签名或启动记录。"""
        receipt = self.confirm_boot()
        route = self._address(browse, viewport_id)
        if (not route or not valid_id(build) or not receipt or receipt.get("id") != build
                or read(self.root / "receipts" / (build + ".json")) != receipt):
            raise Problem("浏览地址或当前安装不一致，请手动回到标注页")
        self._open(route)

    def install(self, allow_provisioning=False, browse=None, viewport_id=None, *, before_launch=None, batch=None):
        """一次安装只绑定一个构建 ID。仅当新进程回传相同 ID 后发放该版本的复拍资格。"""
        self.root.mkdir(mode=0o700, exist_ok=True, parents=True)
        b = settings(self.c)
        if b["PRODUCT_BUNDLE_IDENTIFIER"] != self.bundle:
            raise Problem("工程标识已变化，请重新确认项目与设备")
        build = identifier()
        if before_launch is not None:
            from install_recovery import source_stamp
            stamp = source_stamp(self.c)
        status("编译标注组件与 Debug 应用…")
        with measure(self.root, "build", build=build, batch=batch):
            app = compile_overlay(self.c, self.root, build, b["FULL_PRODUCT_NAME"], allow_provisioning)
        # 构建会耗时，Xcode 并不持有工作台的锁。若期间开发者已撤销修改，
        # 既不能继续覆盖设备，也不能让迟到回执替变更后的源码背书。
        if before_launch is not None and source_stamp(self.c) != stamp:
            raise Problem("构建期间业务源码已变化，请检查当前版本后重试安装")
        status("正在向所选设备安装，并核对新进程的启动回执…")
        # 失败的尝试独立留档，绝不拿上一次成功回执冒充当前安装。
        attempt = dict(id=build, bundle=self.bundle, target=self.udid, at=time.time())
        if not self.sim:
            import target_scope, transfer
            registration = target_scope.policy(self.c)
            if registration and not registration.get("sourceOnly"):
                attempt["identity"] = transfer.identity(app)
        route = self._address(browse,viewport_id)
        if route and browse:
            # 记录的是启动意图。确认正确页面还需手机复拍返回的独立证据。
            attempt["browse"] = browse
        elif route:
            attempt["viewportID"] = viewport_id
        save(self.root / "attempt.json", attempt)
        # 只有设备真的启动了这个 build 才是回执。先让队列落盘关联，再执行可能超时的安装。
        if before_launch is not None:
            before_launch(build, stamp)
        with measure(self.root, "launch", build=build, batch=batch):
            if route:
                self.launch(app,route)
            else:
                self.launch(app)
        with measure(self.root, "receipt", build=build, batch=batch):
            return self._wait_for_boot(build)

    def _wait_for_boot(self, build):
        deadline = time.monotonic() + (25 if self.sim else 45)
        reason = "尚未检测到标注组件"
        while time.monotonic() < deadline:
            time.sleep(0.55 if self.sim else 1.5)
            try:
                self.pull()
                if self.confirm_boot():
                    return build
            except Problem as error:
                reason = str(error)
        raise Problem(f"安装后未收到当前版本的启动凭证。{reason}。请确认已解锁并打开 App。")


def verify_development_team(app, team):
    """实际产物的可调试权限和开发团队必须同时符合本次选择。"""
    # 新版 codesign 默认把权限渲染为 [Dict] 文本。明确请求 XML，
    # 既保留权限值类型，也避免依赖已经弃用的冒号语法。
    raw = command(["codesign", "-d", "--entitlements", "-", "--xml", app])
    try:
        rights = plistlib.loads(raw.encode())
    except (plistlib.InvalidFileException, ExpatError, ValueError) as error:
        raise Problem("无法解析已签名应用的开发权限，已停止安装") from error
    if not (isinstance(rights, dict) and rights.get("get-task-allow") is True
            and rights.get("com.apple.developer.team-identifier") == team):
        raise Problem("仅允许使用选择的团队开发签名，未安装")


def verify_link(log, app, executable, objects):
    """校验实际链接输出，避免把「xcodebuild 返回成功」误当作组件只进了所选 App。

    Xcode 可能把业务代码放在主可执行文件，也可能放在同名调试动态库。
    只解析出现对象名的链接命令，避开日志开头的设置回显和依赖的大量编译命令。
    只读解析参数，绝不执行日志内容。每次构建都会重编含独立回执 ID 的对象。
    """
    if not executable or Path(executable).name != executable:
        raise Problem("无法确定 App 的可执行文件")
    allowed={app/executable, app/(executable+".debug.dylib")}
    linked=set()
    # 链接核对已经需要顺序读日志。复用这次遍历，限制工作台预览的大小，
    # 避免大型工作区重复扫描日志或把第三方依赖产生的大量警告全部留在内存里。
    warning_count, examples = 0, []
    with log.open(errors="replace") as stream:
        for line in stream:
            if line.startswith("warning:") or ": warning:" in line:
                warning_count += 1
                if len(examples) < 3:
                    examples.append(line.strip()[:480])
            if " -o " not in line or not any(obj.name in line for obj in objects):
                continue
            args=shlex.split(line)
            supplied=[str(obj) in args for obj in objects]
            if not any(supplied):
                continue
            # 采用最后一个 -o，避免把前面传给子工具的参数当成最终输出。
            if "-o" not in args:
                raise Problem("链接日志缺少产物路径")
            index=len(args)-args[::-1].index("-o")
            if index>=len(args) or not all(supplied) or Path(args[index]) not in allowed:
                raise Problem("标注对象未完整且独占地链接到所选应用，已停止安装")
            linked.add(Path(args[index]))
    if len(linked)!=1:
        raise Problem("无法确认唯一的标注链接产物，已停止安装")
    host=linked.pop()
    # -j 只返回名称，-gU 仅保留已定义的外部符号。未解析的引用不能证明启动入口存在。
    if (not host.is_file() or host.is_symlink() or
            "_LoopLabStart" not in command(["nm","-gjU",host]).splitlines()):
        raise Problem("所选应用缺少实际的标注启动入口，已停止安装")
    return dict(count=warning_count, examples=examples)


def trusted_installs(config, root, build):
    """同设备同包覆盖安装会保留手机目录，历史只能从本登记自己的启动回执恢复。

    当前版本尚未启动，必须单独列入。旧版本没有完整回执时只隐藏手机历史，
    不删除原始文件，也不从隔壁源码副本、未确认的 attempt 或最新安装号推断。
    """
    if not valid_id(build):
        raise Problem("开发构建缺少合法安装编号")
    ids = {build}
    device, bundle = config.get("device"), config.get("bundle")
    if not device or not bundle or root.is_symlink():
        return sorted(ids)

    def unique(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("回执字段重复")
        return fields

    def invalid_number(_):
        raise ValueError("回执包含非标准数值")

    # 固定目录句柄后只按合法 UUID 文件名读取普通文件。链接、管道、超大文件和
    # 写入中断的单项都不能引入其他来源的安装号，也不应拖累其他有效回执。
    try:
        folder = os.open(root / "receipts", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return sorted(ids)
    try:
        for name in os.listdir(folder):
            uid = name.removesuffix(".json")
            if not name.endswith(".json") or not valid_id(uid):
                continue
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
                try:
                    meta = os.fstat(fd)
                    if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1
                            or not 0 < meta.st_size <= 16 * 1024):
                        continue
                    data = os.read(fd, meta.st_size + 1)
                finally:
                    os.close(fd)
                if len(data) != meta.st_size:
                    continue
                row = json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_number)
                if (isinstance(row, dict) and row.get("id") == uid
                        and row.get("target") == device and row.get("bundle") == bundle):
                    ids.add(uid)
            except (OSError, ValueError, RecursionError):
                continue
    finally:
        os.close(folder)
    return sorted(ids)


def compile_overlay(c, root, build, product, provisioning=False, unsigned=False):
    """将两个本地编译单元只交给这次 Debug 链接。所有权限和签名交由 Xcode 正常生成。"""
    sim = c["platform"] == "sim"
    sdk = "iphonesimulator" if sim else "iphoneos"
    sdkpath = command(["xcrun", "--sdk", sdk, "--show-sdk-path"])
    if Path(product).name != product or not product.endswith(".app"):
        raise Problem("无法安全定位应用产物")
    if root.is_symlink():
        raise Problem("构建缓存不能指向其他目录")
    if any(x in str(root) for x in ['"', '\n', '$', '\\']):
        raise Problem("构建缓存路径含不支持的特殊字符")
    root.mkdir(parents=True, exist_ok=True)
    source = root / "LoopBuild.swift"
    installs = json.dumps(trusted_installs(c, root, build))
    entry = instrument.profile(c)
    key = json.dumps(entry["key"]) if entry else "nil"
    argument = json.dumps(entry["argument"]) if entry else "nil"
    # 生成文件也使用原子替换，避免旧缓存中的链接将新安装清单写入其他工程。
    import target_scope
    registration = target_scope.policy(c)
    # 事件码已通过 ASCII 校验，生成的是不可变字典，手机不从业务偏好中加载匹配规则。
    import navigation
    paths = navigation.routes(c, root)
    rules = ", ".join(json.dumps(k) + ": " + json.dumps(v) for k,v in registration.get("events",{}).items())
    events = "    static let eventRules: [String: [String]] = [" + (rules or ":") + "]\n" if registration else ""
    # 把本次编号编入标注模块。覆盖安装可能沿用原来的数据容器，若从容器里读取编号
    # 再原样回传，旧进程也能给新安装写回执。这里的常量随实际启动的代码一起变化。
    template = ('// 仅本次开发构建使用。\n' +
                'enum LoopBuild {\n    static let id = "' + build + '"\n' +
                events + navigation.swift(paths, navigation.tab_hosts(root) if paths else []) +
                '    static let trustedInstalls: Set<String> = ' + installs + '\n' +
                '    static let browseKey: String? = ' + key + '\n' +
                '    static let browseArgument: String? = ' + argument + '\n}\n')
    save_bytes(source, template.encode("utf-8"))
    # 使用本次构建目录下所选 App Target 的实际 Debug 设置。让两个对象文件和宿主
    # 使用相同的最低系统版本，保留小版本号，不向 Xcode 或依赖传入部署版本覆盖值。
    derived = root/"DD"
    automatic = provisioning and not unsigned and not sim
    b = settings(c,derived,unsigned,provisioning=automatic)
    if product != b["FULL_PRODUCT_NAME"]:
        raise Problem("目标产物已变化，拒绝继续构建")
    target = "arm64-apple-ios" + b["IPHONEOS_DEPLOYMENT_TARGET"] + ("-simulator" if sim else "")
    module, obj = root / "Markup.o", root / "Bootstrap.o"
    # 只有 Mac 明确登记的产品编译诊断采集器，其他包连观察代码都不链接。
    from source_scope import enabled
    flags = ["-DLOOPLAB_OBSERVATIONS"] if enabled(c, "diagnostics") else []
    if registration:
        flags.append("-DLOOPLAB_TARGET_SCOPE")
    if paths:
        # 只给标注模块引入无参构造桥，不改变业务 Target 的头文件或编译参数。
        flags.extend(["-DLOOPLAB_NAVIGATION", "-import-objc-header", ROOT / "Tools/Navigation.h"])
    swift = sorted((ROOT / "Overlay").glob("*.swift"))
    command(["xcrun", "swiftc", "-sdk", sdkpath, "-target", target, "-DDEBUG", *flags, "-swift-version", "5",
             "-parse-as-library", "-warnings-as-errors", "-module-name", "LoopLabMarkup",
             "-whole-module-optimization", "-emit-object", "-o", module,
             ROOT / "Shared/Wire.swift", source, *swift], timeout=150, log=root / "overlay.log")
    command(["xcrun", "clang", "-fobjc-arc", "-fmodules", "-isysroot", sdkpath, "-target", target,
             "-Wall", "-Werror", "-c", ROOT / "Tools/Bootstrap.m", "-o", obj])
    # 两种设置在不同阶段生效。链接选项把启动代码和标注窗口带进宿主，
    # 源码映射让编译器在业务控件处生成定位标记。没有可标记的声明时仍要链接窗口。
    args = build_args(c,derived,unsigned)
    args += scoped_overrides(c,b,module,obj,unsigned)
    with measure(root, "mapping", build=build):
        args += instrument.swift_flags(c,b,root,build)
    if automatic:
        args.append("-allowProvisioningUpdates")
    args.append("build")
    log = root / "build.log"
    # 与 Xcode 一致，由各目标自己的设置决定什么属于编译失败。command 会传播
    # 非零退出码。成功日志里的普通警告只用于展示，不跳过后续产物、链接与签名检查。
    with measure(root, "xcodebuild", build=build):
        command(args, log=log, timeout=360)
    app = Path(b["TARGET_BUILD_DIR"]) / product
    if not app.resolve().is_relative_to(derived.resolve()):
        raise Problem("目标产物不在独立构建缓存内，请核对自定义输出路径")
    if not app.is_dir() or app.is_symlink():
        raise Problem("找不到 Xcode 的标准 Debug 产物")
    info = plistlib.loads((app / "Info.plist").read_bytes())
    if c["bundle"] != info["CFBundleIdentifier"]:
        raise Problem("产物与选定的工程标识不符")
    warnings = verify_link(log,app,info.get("CFBundleExecutable"),(module,obj))
    if not unsigned:
        command(["codesign", "--verify", "--strict", "--deep", app])
        if not sim:
            verify_development_team(app, c["team"])
    # 每个工程、设备的摘要随最近一次成功构建更新。它只用于 Mac 展示，不进入手机回执。
    # 日志已保存在 build.log，预览写入失败不能改变成功构建的安装结果。
    try:
        save(root / "build-warnings.json", warnings)
    except (OSError, Problem):
        pass
    return app
