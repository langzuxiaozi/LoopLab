"""从 Xcode 给出的产品工程解析源文件归属，能力和清单仅保存在当前工作台。"""
import hashlib
import json
import os
from pathlib import Path
import re

import common
from common import Problem


def _path(c):
    return common.storage(c) / "development.json"


def policy(c):
    if not c or not c.get("sourceRoot") or not c.get("bundle"):
        return {}
    path = _path(c)
    if not path.exists():
        return {}
    if path.resolve() != path:
        raise Problem("工程登记不能通过链接读取")
    row = common.read(path)
    if not isinstance(row, dict) or row.get("scope") != c or row.get("version") != 1:
        raise Problem("本机登记的目标或业务目录已变化")
    return row


def editor_root(c):
    """整工程授权必须把 Codex 的可写目录收窄到业务副本。相同登记复用路径，允许原生线程重连。"""
    folder = common.edit_root(c)
    row = policy(c)
    if "inputs" not in row:
        return folder
    identity = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:24]
    work = common.storage(c) / "editing" / identity
    if work.resolve() != work or work.is_relative_to(folder):
        raise Problem("业务源码副本不能使用链接或放入原工程")
    work.mkdir(parents=True, exist_ok=True)
    return work


def _belongs(obj, root, files):
    """只沿真实 group 相对路径遍历。虚拟分组的展示名不能当作磁盘路径。"""
    refs = {}
    stack = [(obj["mainGroup"], root)]
    visited = set()
    while stack:
        key, parent = stack.pop()
        if key in visited:
            raise Problem("工程文件组含重复引用，无法确定文件归属")
        visited.add(key)
        item = files[key]
        origin = item.get("sourceTree", "<group>")
        if origin not in ("<group>", "SOURCE_ROOT", "<absolute>"):
            continue
        raw = (root if origin == "SOURCE_ROOT" else parent) / item.get("path", "")
        # CocoaPods 的 Development Pods 常用 ../模块名。允许规范化的相对路径，
        # 但路径经过软链接后的真实结果必须一致，最终文件还需通过业务目录边界。
        path = Path(os.path.normpath(raw))
        if "$" in str(path) or raw.resolve() != path:
            continue
        if item["isa"] == "PBXGroup":
            stack.extend((i, path) for i in item.get("children", []))
        elif item["isa"] in ("PBXFileReference", "PBXFileSystemSynchronizedRootGroup"):
            refs[key] = path
    return refs


class Project:
    """把 PBX 对象表索引一次。仅沿目标依赖和链接产品访问本工程已有的库。"""
    def __init__(self, project):
        pbx = project / "project.pbxproj"
        if pbx.resolve() != pbx or not pbx.is_file():
            raise Problem("所选产品缺少可验证的 Xcode 工程文件")
        raw = json.loads(common.command(["/usr/bin/plutil", "-convert", "json", "-o", "-", pbx]))
        self.directory = project.parent
        self.objects = raw["objects"]
        self.app = self.objects[raw["rootObject"]]
        self.refs = _belongs(self.app, self.directory, self.objects)
        self.referenced = set(self.refs.values())
        self.targets = {tid: self.objects[tid] for tid in self.app["targets"]}
        self.products = {t["productReference"]: key for key, t in self.targets.items() if t.get("productReference")}

    def application(self, name):
        ids = [i for i, t in self.targets.items() if t.get("name") == name
               and t.get("productType") == "com.apple.product-type.application"]
        if len(ids) != 1:
            raise Problem("无法唯一确认所选 App Target")
        return ids[0]

    # 工程导航器里的文件未必参与构建。沿 Target → 构建阶段 → PBXBuildFile 查归属。
    # 例如 Sources 阶段列出的是构建记录，取出它的 fileRef 才能去 self.refs 查磁盘路径。
    def records(self, tid, phases, *, unfiltered=False):
        for phase in self.targets[tid].get("buildPhases", []):
            part = self.objects[phase]
            if part["isa"] in phases:
                for key in part.get("files", []):
                    record = self.objects[key]
                    if unfiltered or not ("platformFilter" in record or "platformFilters" in record):
                        yield record

    def linked(self, tid):
        return self.records(tid, {"PBXFrameworksBuildPhase"})

    def reachable(self, roots):
        # 用集合消除菱形依赖。即便工程里有循环或依赖测试宿主，也不会沿边进入另一 App。
        reached, todo = set(), list(roots)
        libraries = {"com.apple.product-type." + kind for kind in
                     ("framework", "framework.static", "library.static", "library.dynamic")}
        while todo:
            tid = todo.pop()
            if tid in reached:
                continue
            reached.add(tid)
            # 工程既可以显式声明依赖 Target，也可以在链接阶段引用它的产物。后者需要先通过
            # productReference 反查生产它的 Target，只读 dependencies 会漏掉这类本地库。
            edges = {self.products.get(row.get("fileRef")) for row in self.linked(tid)}
            for key in self.targets[tid].get("dependencies", []):
                edge = self.objects[key]
                if "platformFilter" not in edge and "platformFilters" not in edge:
                    edges.add(edge.get("target"))
            todo.extend(key for key in edges if self.targets.get(key, {}).get("productType") in libraries)
        return reached

    def members(self, tid, folder, candidates=None, *, bridging=None, other=False):
        """显式编译阶段读取精确文件路径，同步组只遍历与授权目录相交的部分。"""
        import source_scope
        names = set()
        for record in self.records(tid, {"PBXSourcesBuildPhase", "PBXHeadersBuildPhase"}, unfiltered=other):
            ref = self.refs.get(record.get("fileRef"))
            if ref is not None:
                names.add(ref)
        for group in self.targets[tid].get("fileSystemSynchronizedGroups", []):
            if group not in self.refs:
                raise Problem("无法确认文件同步组的范围")
            directory = self.refs[group]
            if not (folder.is_relative_to(directory) or directory.is_relative_to(folder)):
                continue
            start = folder if folder.is_relative_to(directory) else directory
            if any(map(common.excluded_directory, start.relative_to(folder).parts)):
                continue
            # 同一个同步目录可能被多个 Target 使用，但成员例外按 Target 生效。例外里的路径
            # 相对同步组根目录，即使授权目录更深，也不能改用起点 start 去拼。
            excluded = set()
            for key in self.objects[group].get("exceptions", []):
                exc = self.objects[key]
                if exc.get("target") == tid:
                    excluded.update(directory / n for n in exc.get("membershipExceptions", []))
            paths = ((folder / p for p in candidates) if candidates is not None
                     else source_scope.walk_sources(start, synchronized=True))
            names.update(p for p in paths if p.is_relative_to(directory)
                         and not any(p.is_relative_to(x) for x in excluded))
        if bridging:
            names.add(self.directory / bridging)
        names = {p for p in names if source_scope.eligible(p, folder)
                 and (p.relative_to(folder) in candidates if candidates is not None else p.is_file())}
        if other and candidates is None:
            # 跨组件模式只需要排除其他产品列明的成员，不读取未授权 App 的源码内容。
            return names
        # 只跟随已有 PBX 引用的同目录双引号头文件，不能借助 #import 访问任意文件。
        pending = list(names)
        while pending:
            file = pending.pop()
            if file.suffix not in (".m", ".h"):
                continue
            key = file.relative_to(folder)
            if candidates is None:
                if file.stat().st_nlink != 1:
                    continue
                text = source_scope.Sources(folder, mixed=True, members=[key])[key]
            else:
                text = candidates[key]
            for rel in re.findall(r'^\s*#(?:import|include)\s*"([^"\n]+\.h)"', text, re.M):
                header = file.parent / rel
                if (not Path(rel).is_absolute() and header not in names and header in self.referenced and header.is_file()
                        and source_scope.eligible(header, folder)
                        and (candidates is None or header.relative_to(folder) in candidates)):
                    names.add(header)
                    pending.append(header)
        return names


def membership(project, target, folder, candidates, bridging=None):
    """保留独立业务目录的旧版登记语义，只授权独属于 App 的文件。"""
    graph = Project(project)
    selected = graph.application(target)
    exclusive = graph.members(selected, folder, candidates, bridging=bridging)
    # 收集所选产品的构建记录时跳过带平台过滤条件的项。枚举其他产品时保留这些项，
    # 否则共享文件可能因为某个过滤条件被漏掉，最后被当作本 App 独有。
    for tid in graph.targets.keys() - {selected}:
        exclusive.difference_update(graph.members(tid, folder, candidates, other=True))
    allowed = sorted(str(p.relative_to(folder)) for p in exclusive)
    if not any(n.endswith((".swift", ".m")) for n in allowed):
        raise Problem("没有可独立归属于所选 App 的编译文件，检查目标和业务目录")
    return allowed


def permissions(path):
    """可选文件只描述已有浏览入口和固定事件名。拒绝路径、脚本、任意日志模式。"""
    spec = common.read(Path(path)) if path else {}
    if not isinstance(spec, dict) or spec.keys() - {"browse", "events"}:
        raise Problem("能力配置只接受 browse 和 events")
    def token(value):
        return isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", value)
    browse = spec.get("browse", {})
    if (not isinstance(browse, dict) or (browse and set(browse) != {"key", "argument", "routeRoot"})
            or not all(token(k) for k in browse.values())):
        raise Problem("只读入口应声明偏好键、参数名与路由前缀")
    events = spec.get("events", {})
    if (not isinstance(events, dict) or len(events)>8 or any(not token(k) or not isinstance(v,list)
            or not 1 <= len(v) <= 40 or not all(token(x) for x in v) for k,v in events.items())):
        raise Problem("只接受明确列出的日志分类和事件码")
    return browse, events


def register(c, settings, spec=None, *, dependencies=False, automatic=False):
    import source_scope
    folder = common.edit_root(c, registering=True)
    if not settings.get("PROJECT_FILE_PATH"):
        raise Problem("未能从 Xcode 获取所选 App 的工程文件，请检查 Scheme 和 Target")
    project = Path(settings["PROJECT_FILE_PATH"])
    if (settings["TARGET_NAME"] != c["target"] or settings["PRODUCT_BUNDLE_IDENTIFIER"] != c["bundle"]
            or not project.is_relative_to(Path(c["project"])) or project.suffix != ".xcodeproj"):
        raise Problem("产品与登记不符，不能扩大编辑范围")
    browse, events = permissions(spec)
    pbx = project / "project.pbxproj"
    import business_graph
    row = dict(version=1, scope=c, graph=str(pbx), digest=business_graph.digest(pbx), mixed=True,
               diagnostics=bool(events), browse=browse, events=events)
    if dependencies or folder == Path(c["project"]) or common.package_directory(folder, Path(c["project"])):
        try:
            graph = business_graph.BusinessGraph(Path(c["project"]), folder)
            row.update(graph.resolve(project, settings), sourceOnly=automatic)
        except (KeyError, TypeError, ValueError, OSError) as error:
            raise Problem("无法解析所选目标的本地依赖，请核对工程与依赖清单") from error
    else:
        files = source_scope.Sources(folder, mixed=True)
        names = membership(project, c["target"], folder, files, settings.get("SWIFT_OBJC_BRIDGING_HEADER"))
        row.update(files=names, excluded=sorted(set(map(str,files)) - set(names)))
    if row["digest"] != business_graph.digest(pbx):
        raise Problem("登记期间工程设置发生变化")
    if _path(c).is_symlink() or _path(c).parent.resolve()!=_path(c).parent:
        raise Problem("登记目录不能通过链接写入")
    previous = policy(c)
    if automatic and "inputs" in previous and not previous.get("sourceOnly"):
        # 在工作台重新选择同一登记时保留曾经显式配置的浏览入口与事件白名单。
        row.update({key: previous[key] for key in ("sourceOnly", "diagnostics", "events", "browse")})
    if previous == row:
        return row
    if previous or (common.storage(c) / "queue.json").exists():
        import workflow
        state=common.read(common.storage(c)/"queue.json",{})
        if workflow.worker_running(common.storage(c)) or state.get("mcp",{}).get("active"):
            raise Problem("有运行中的监听或批次，请先等待空闲并停止监听")
    common.save(_path(c), row)
    return row


def scoped_sources(c, *, app_only=False):
    """注册后不自动扩权，工程文件或已登记源文件被替换时要求重新核对。"""
    import source_scope
    row = policy(c)
    # None 专指未登记，调用方可沿用原有 SwiftUI 扫描。已有登记一旦失效就要报错，
    # 否则按目录重新枚举可能把被排除的其他产品源码带进来。
    if not row:
        return None
    if "inputs" in row:
        import business_graph
        business_graph.check_inputs(Path(c["project"]), row["inputs"])
        allowed = {Path(p) for p in row["files"]}
        files = source_scope.Sources(common.edit_root(c), mixed=True, members=allowed)
        if set(files.index) != allowed:
            raise Problem("已登记的业务源码发生变化，请重新保存工程")
        if app_only:
            # VFS 和标注符号只注入宿主 App，业务组件仍参与静态检索、差异和写回。
            app = set(row["appFiles"])
            files.index = {p: identity for p, identity in files.index.items() if str(p) in app}
        return files
    graph = Path(row["graph"])
    if graph.resolve()!=graph or hashlib.sha256(graph.read_bytes()).hexdigest()!=row["digest"]:
        raise Problem("Xcode 目标成员发生变化，请重新登记文件范围")
    files = source_scope.Sources(common.edit_root(c), mixed=True)
    permitted = {Path(n) for n in row["files"]}
    if set(files.index) != permitted | {Path(n) for n in row.get("excluded",[])}:
        raise Problem("业务目录文件清单发生变化，请重新核对目标归属")
    files.index = {k:v for k,v in files.index.items() if k in permitted}
    return files
