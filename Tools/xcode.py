"""用 Xcode 本身解析工作区、Scheme 与实际可运行的 App，统一配置与交付的判定规则。"""
import json
from pathlib import Path
import re
from common import Problem, command, edit_root, storage

APP = "com.apple.product-type.application"
# Xcode 会在每个 Target 自己的设置上下文中展开这条表达式。使用 Xcode 返回的值，
# 避免手工猜测标点、空格或 Unicode 的 identifier 转换规则。
SCOPE = "LOOPLAB_SCOPE=$(PLATFORM_NAME:identifier)_$(PRODUCT_TYPE:identifier)_$(PROJECT_NAME:identifier)_$(TARGET_NAME:identifier)"


def container_flag(path):
    if path.suffix not in (".xcworkspace",".xcodeproj"):
        raise Problem("请指定 Xcode 工作区或工程")
    return "-workspace" if path.suffix==".xcworkspace" else "-project"


def containers(config):
    """列出当前层的构建入口。预览可以展示歧义，构建仍只接受唯一入口。"""
    raw = config.get("container") or config.get("project")
    if not raw:
        raise Problem("请先选择工程")
    path = Path(raw).expanduser().absolute()
    if not path.is_dir() or path.is_symlink():
        raise Problem("工程不存在或使用了符号链接")
    if path.suffix in (".xcworkspace",".xcodeproj"):
        if config.get("container") and (path.parent!=Path(config["project"]) or path.resolve()!=path):
            raise Problem("保存的容器和工程路径不匹配")
        if path.parent.suffix==".xcodeproj":
            raise Problem("不要选择 xcodeproj 内的内部工作区")
        return [path.resolve()]
    # 同目录有 CocoaPods 生成的 workspace 和原 project 时优先整个依赖图。
    # 只检索这个目录的一层，不进入 Pods、子项目或用户目录猜测入口。
    for ext in (".xcworkspace",".xcodeproj"):
        matches=sorted(p for p in path.glob("*"+ext) if p.is_dir() and not p.name.startswith("."))
        if matches:
            if any(p.is_symlink() for p in matches):
                raise Problem("容器不能是符号链接")
            return [p.resolve() for p in matches]
    raise Problem("未找到 .xcworkspace 或 .xcodeproj")


def project_file(config):
    matches = containers(config)
    if len(matches) != 1:
        raise Problem("发现多个项目入口，请明确选择一个 " + matches[0].suffix)
    return matches[0]


def inspect(project):
    path=project_file({"project":project})
    data=json.loads(command(["xcodebuild",container_flag(path),path,"-list","-json",
                             "-skipPackageUpdates","-disableAutomaticPackageResolution"],timeout=120))
    return dict(container=str(path),schemes=data.get("workspace",data.get("project",{})).get("schemes",[]))


def build_args(c,derived,unsigned=False):
    path=project_file(c)
    # 设备只决定 Run 的目的地。全局 -sdk 会覆盖同一 Scheme 内 Watch 和配套 Pods
    # 自己的 SDKROOT，导致它们按 iOS 而非 watchOS 检查最低系统版本。
    platform = "iOS Simulator" if c["platform"] == "sim" else "iOS"
    dest = "generic/platform=" + platform if unsigned else "id=" + c["device"]
    # 查询和构建都沿用各 Target 的架构、部署版本和警告策略。只有独立编译
    # LoopLab 对象文件的 swiftc / clang 命令需要显式 SDK 和严格的警告检查。
    return ["xcodebuild",container_flag(path),path,"-scheme",c["scheme"],"-configuration","Debug",
            "-destination",dest,
            "-derivedDataPath",derived,"-destination-timeout","15","-skipPackageUpdates",
            "-disableAutomaticPackageResolution",SCOPE]


def app_settings(rows,c,provisioning=False):
    # 同一个 Scheme 可能返回 iOS 和 watchOS 两个 .app。先限定宿主平台，再判断
    # 是否需要选择 Target。保留完整 rows 用于签名和作用域冲突检查。
    platform = "iphonesimulator" if c["platform"] == "sim" else "iphoneos"
    apps=[r["buildSettings"] for r in rows if r.get("buildSettings",{}).get("PRODUCT_TYPE")==APP
          and r["buildSettings"].get("WRAPPER_EXTENSION")=="app"
          and r["buildSettings"].get("PLATFORM_NAME")==platform]
    if not apps:
        raise Problem("请选择与当前设备平台匹配的 iOS App Scheme")
    selected=[b for b in apps if not c.get("target") or c["target"]==b["TARGET_NAME"]]
    if len(selected)!=1:
        names="、".join(b["TARGET_NAME"] for b in apps)
        raise Problem("Scheme 需要唯一可运行的 iOS App，请指定 Target。可用应用为 "+(names or "无"))
    b=selected[0]
    # -allowProvisioningUpdates 是 Scheme 级开关。即使链接参数已经隔离，也不允许
    # 自动为其他 App、扩展或需要 profile 的产品办理签名。已备好签名时不受此限制。
    if provisioning:
        for row in rows:
            other = row.get("buildSettings", {})
            if other is b or other.get("CODE_SIGNING_ALLOWED") == "NO":
                continue
            if (other.get("WRAPPER_EXTENSION") in ("app", "appex")
                    or other.get("PROVISIONING_PROFILE_REQUIRED") == "YES"):
                raise Problem("Scheme 包含其他需签名产品，请使用独立 Scheme 或先准备好签名再普通安装")
    # 名称转成 identifier 后，连字符和空格等差异可能消失。即使按原名只找到一个 App，
    # 另一个 Target 若展开出相同的键，也会拿到下方 scoped_overrides 传入的链接参数。
    scope=b.get("LOOPLAB_SCOPE","")
    if (not re.fullmatch(r"[A-Za-z0-9_]+",scope)
            or sum(r.get("buildSettings",{}).get("LOOPLAB_SCOPE")==scope for r in rows)!=1):
        raise Problem("无法唯一确定目标的链接范围，请为所选 App 使用独立的 Scheme")
    if b.get("CONFIGURATION")!="Debug":
        raise Problem("请选择具有 Debug 编译配置的 iOS App")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+",b.get("PRODUCT_BUNDLE_IDENTIFIER","")):
        raise Problem("无法确认应用标识")
    if c.get("bundle") and c["bundle"]!=b["PRODUCT_BUNDLE_IDENTIFIER"]:
        raise Problem("应用标识已变化，请重新选择工程和设备")
    # 这里只限制组件可跟随的 App 部署版本。实际标注能力由设备运行时单独判断。
    # 该值会直接进入 Swift 和 Clang 的目标三元组，必须是 Xcode 展开后的完整数字版本。
    version=b.get("IPHONEOS_DEPLOYMENT_TARGET","")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){0,2}",version):
        raise Problem("无法读取所选 App 的有效最低部署版本，请检查 IPHONEOS_DEPLOYMENT_TARGET")
    if int(version.split(".")[0]) < 15:
        raise Problem("所选 App 的最低部署版本需为 iOS 15 或更高，使用标注功能的设备需运行 iOS 17 或更高版本")
    return b


def settings_rows(c,derived=None,unsigned=False):
    """工作台需要先看到所有产品才能让用户消除歧义。与保存、构建共用相同的查询参数。"""
    folder=derived or storage(c)/"inspect"
    args=build_args(c,folder,unsigned)
    rows = json.loads(command(args+["-showBuildSettings","-json"],timeout=150))
    # Xcode 会将 /private/var 等系统目录缩写成 /var。只规范化工程目录以上的别名，
    # 不解析工程内的子路径，保留成员检查对软链接、越界和不存在文件的拒绝。
    base = Path(c["project"])
    for row in rows:
        values = row.get("buildSettings", {})
        if values.get("PRODUCT_TYPE") != APP:
            continue
        for key in ("PROJECT_FILE_PATH", "PODS_PODFILE_DIR_PATH", "PODS_ROOT", "SWIFT_OBJC_BRIDGING_HEADER"):
            path = Path(values.get(key) or "")
            if path.is_absolute() and not path.is_relative_to(base):
                for parent in path.parents:
                    if parent.name == base.name and parent.resolve() == base:
                        values[key] = str(base / path.relative_to(parent))
                        break
    return rows


def settings(c,derived=None,unsigned=False,provisioning=False):
    return app_settings(settings_rows(c,derived,unsigned),c,provisioning)


def scoped_overrides(c,b,module,bootstrap,unsigned):
    """未命中时保留所有原值，尤其是 CocoaPods 的 -ObjC、框架名与每个依赖的签名策略。
    自动签名只给本人选择的应用，附属目标需要工程自己已有的签名配置。
    """
    # 命令行上的 OTHER_LDFLAGS 会传给整个 Scheme。让 Xcode 在每个 Target 内先展开
    # LOOPLAB_SCOPE，再查对应的 LL_LINK 变量。这里只给宿主的键填入两个目标文件，
    # 其他键没有新增值，$(inherited) 则保留各自已有的链接参数。
    key=b["LOOPLAB_SCOPE"]
    args=[f'LL_LINK_{key}="{module}" "{bootstrap}"',
          'OTHER_LDFLAGS=$(inherited) $(LL_LINK_$(LOOPLAB_SCOPE))']
    if unsigned:
        args.append("CODE_SIGNING_ALLOWED=NO")
    elif c["platform"]=="device":
        # 已有团队与所选一致时完整沿用项目签名配置，尤其不能强制手动签名切换为自动。
        # 缺少团队或显式改选时也只对当前 App 临时补值，其他产品仍继承各自设置。
        configured = (b.get("DEVELOPMENT_TEAM") or "").strip()
        if configured == c["team"]:
            return args
        signing = [("DEVELOPMENT_TEAM", c["team"])]
        # Xcode 可能在未选团队时提供默认的开发证书名称。逐项保留已有值，
        # 只有未声明签名风格和描述文件的新工程才沿用开发副本的自动签名默认值。
        if not configured and not any(b.get(k) for k in ("CODE_SIGN_STYLE", "PROVISIONING_PROFILE",
                                                         "PROVISIONING_PROFILE_SPECIFIER")):
            signing.append(("CODE_SIGN_STYLE","Automatic"))
            if not b.get("CODE_SIGN_IDENTITY"):
                signing.append(("CODE_SIGN_IDENTITY","Apple Development"))
        for name,value in signing:
            args.extend([f'LL_{name}_{key}={value}',f'{name}=$(LL_{name}_$(LOOPLAB_SCOPE):default=$(inherited))'])
    return args


def pin_source(c,requested="",*,registering=False,build_settings=None,spec=None,discovered=False):
    """保存时复用本次 Xcode 查询。显式根目录和本地组件必须通过实际产品的成员检查。"""
    base=Path(c["project"])
    folder=Path(requested).expanduser() if requested else Path(c["target"])
    if not folder.is_absolute():
        folder=base/folder
    if not requested and not folder.is_dir():
        if build_settings and build_settings.get("PROJECT_FILE_PATH"):
            folder=base
        elif (list(base.glob("*.swift")) or registering and list(base.glob("*.m"))) and Path(c["container"]).suffix==".xcodeproj":
            folder=base
        else:
            raise Problem("请指定此 App 的 业务源码目录 --source-root")
    c["sourceRoot"]=str(folder.absolute())
    if build_settings is not None:
        import common
        import target_scope
        root = edit_root(c, registering=True)
        # 保留独立 App 目录的原有会话。整棵工程、组件目录和跨模块的父目录
        # 只能走目标清单，登记失败绝不回退到按扩展名扫描整个工程。
        graph = (root == base or common.package_directory(root, base)
                 or (root != base / c["target"] and bool(build_settings.get("PROJECT_FILE_PATH"))))
        if discovered and not graph and not registering:
            # 自动识别的新工程即使目录恰好与 Target 同名，也要按编译成员隔离其他产品。
            # 已有独立会话及显式登记保留原编辑路径、日志能力与上下文，不做隐式迁移。
            import source_scope
            previous = target_scope.policy(c)
            graph = "inputs" in previous or (not previous and not (storage(c) / "queue.json").exists()
                                              and not source_scope.enabled(c, "mixed"))
        if graph or registering:
            target_scope.register(c, build_settings, spec, dependencies=graph, automatic=not registering)
            return
    root=edit_root(c)
    from agent import project_sources
    # 复用同一次源码枚举。根目录只有零散 Swift 文件时可以自动选择，
    # 但如果还有嵌套的业务目录，必须让用户明确哪一棵源码树属于此应用。
    # 登记时只枚举候选，实际权限由新目标清单决定。不能在这里套用可能已失效的旧登记。
    if registering:
        from source_scope import Sources
        files = Sources(root, mixed=True)
    else:
        files=project_sources(c)
    if not requested and root==base and any(len(path.parts)>1 for path in files):
        raise Problem("工程含多层业务源码，请明确指定业务目录 --source-root")
