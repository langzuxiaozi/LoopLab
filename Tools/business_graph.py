"""按选中 App 的实际链接关系生成本机编辑清单。不会执行 Podfile、改写工程或安装依赖。"""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

import common
import source_scope
from common import Problem
from target_scope import Project


def digest(path):
    if path.resolve() != path or not path.is_file():
        raise Problem("工程或依赖清单已移动，请重新保存工程")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_inputs(base, inputs):
    """领取和写回都复查登记依据。清单变化只能由用户再次保存工程来授权。"""
    for key, value in inputs.items():
        path = base / key
        if not path.is_relative_to(base) or digest(path) != value:
            raise Problem("目标成员或本地依赖已变化，请重新保存工程以更新业务源码范围")


def _local(base, raw):
    """先规范化 .. 再检查真实路径，拒绝软链接、未展开变量和远程 URL。"""
    if not raw or "$" in raw or "://" in raw:
        return None
    path = base / raw
    normalized = Path(os.path.normpath(path))
    return normalized if path.resolve() == normalized and normalized.is_dir() else None


def _pod_paths(lock):
    """只接受 CocoaPods 锁文件 EXTERNAL SOURCES 中标准的本地 :path: 标量。"""
    active, name = False, None
    for line in lock.splitlines():
        if line and not line.startswith(" "):
            active, name = line == "EXTERNAL SOURCES:", None
        if not active:
            continue
        if line.startswith("  ") and not line.startswith("   "):
            match = re.fullmatch(r"  ([\w.+-]+):", line)
            name = match.group(1) if match else None
        if name and line.startswith("    :path: "):
            value = line.split(":path:", 1)[1].strip()
            if value[:1] in ("'", '"') and value.endswith(value[0]):
                value = value[1:-1]
            yield name, value


class BusinessGraph:
    def __init__(self, base, folder):
        self.base = base
        self.folder = folder
        self.inputs = {}
        self.packages = {}

    def track(self, path):
        if not path.is_relative_to(self.base):
            raise Problem("依赖清单超出所选工程范围")
        self.inputs.setdefault(str(path.relative_to(self.base)), digest(path))

    def component(self, directory):
        # 容器内的依赖可能在所选子目录外。仅用其声明解析下游，本次授权仍限于 folder。
        return (directory is not None and directory.is_relative_to(self.base)
                and not any(map(common.excluded_directory, directory.relative_to(self.base).parts)))

    def pods(self, graph, reached, settings):
        """需要同时满足 App 链接聚合目标、Pods 工程可达、锁文件声明本地路径三个条件。"""
        podfile_dir = _local(graph.directory, settings.get("PODS_PODFILE_DIR_PATH") or str(self.base))
        if not self.component(podfile_dir):
            return set()
        root = _local(podfile_dir, settings.get("PODS_ROOT") or "Pods")
        lock = podfile_dir / "Podfile.lock"
        if not root or not root.is_relative_to(self.base) or not lock.is_file():
            return set()
        self.track(lock)
        if (podfile_dir / "Podfile").is_file():
            self.track(podfile_dir / "Podfile")
        paths = {name: _local(podfile_dir, path) for name, path in _pod_paths(lock.read_text("utf-8"))}
        local = {name: path for name, path in paths.items() if self.component(path)}
        if not local:
            return set()
        manifest = root / "Manifest.lock"
        if manifest.exists():
            self.track(manifest)
            if manifest.read_bytes() != lock.read_bytes():
                raise Problem("Podfile.lock 与已安装 Pods 不一致，请先按工程原有流程同步依赖")
        project = root / "Pods.xcodeproj"
        if not (project / "project.pbxproj").is_file():
            return set()
        self.track(project / "project.pbxproj")
        pods = Project(project)
        # 以已链接产物的真实文件名匹配，兼容 libPods-*.a 和 Pods_*.framework。
        # 使用自定义 xcconfig 的项目也可匹配；绝不按 Scheme 名猜测聚合目标。
        linked, configs = set(), set()
        for tid in reached:
            for record in graph.linked(tid):
                ref = graph.objects.get(record.get("fileRef"), {})
                linked.add(Path(ref.get("path", "")).name)
            group = graph.objects.get(graph.targets[tid].get("buildConfigurationList"), {})
            for key in group.get("buildConfigurations", []):
                config = graph.objects[key]
                if config.get("name") == settings.get("CONFIGURATION", "Debug"):
                    path = graph.refs.get(config.get("baseConfigurationReference"))
                    if path and path.is_relative_to(root / "Target Support Files"):
                        configs.add(path.parent.name)
        roots = set()
        for tid, target in pods.targets.items():
            name = target.get("name", "")
            product = pods.objects.get(target.get("productReference"), {}).get("path")
            if name.startswith("Pods-") and (name in configs or product and Path(product).name in linked):
                roots.add(tid)
        files = set()
        for tid in pods.reachable(roots) - roots:
            name = pods.targets[tid].get("name", "")
            # 同一 Pod 的多套构建变体会追加后缀，最长的完整名称优先。
            match = max((n for n in local if name == n or name.startswith(n + "-")), key=len, default=None)
            if not match:
                continue
            directory = local[match]
            if not (directory.is_relative_to(self.folder) or self.folder.is_relative_to(directory)):
                continue
            for spec in (directory / (match + ".podspec"), directory / (match + ".podspec.json")):
                if spec.is_file():
                    self.track(spec)
            # 先收窄到两者的交集，再读取编译成员和同目录头文件。
            scope = directory if directory.is_relative_to(self.folder) else self.folder
            files.update(pods.members(tid, scope))
        return files

    def describe(self, directory):
        """由 SwiftPM 解释条件、显式 sources 和 exclude，临时工作目录独立于业务工程。"""
        if directory not in self.packages:
            self.track(directory / "Package.swift")
            for variant in directory.glob("Package@swift-*.swift"):
                self.track(variant)
            with tempfile.TemporaryDirectory(prefix="looplab-spm-") as scratch:
                data = common.command(["xcrun", "swift", "package", "--package-path", directory,
                                       "--scratch-path", scratch, "--disable-automatic-resolution",
                                       "describe", "--type", "json"], timeout=90)
            self.packages[directory] = json.loads(data)
        return self.packages[directory]

    def product(self, directories, name):
        """根据产品的实际 targets 展开，缺少来源或同名冲突时不猜测归属。"""
        matches = []
        for directory in set(directories):
            if not self.component(directory) or not (directory / "Package.swift").is_file():
                continue
            for product in self.describe(directory).get("products", []):
                if product.get("name") == name and "library" in product.get("type", {}):
                    matches.append((directory, product["targets"]))
        if len(matches) != 1:
            return []
        directory, targets = matches[0]
        return [(directory, target) for target in targets]

    def swiftpm(self, graph, reached):
        """从本地产品进入，跟随同包 target_dependencies 和跨包 fileSystem 产品依赖。"""
        packages = {key: _local(graph.directory, item.get("relativePath"))
                    for key, item in graph.objects.items() if item.get("isa") == "XCLocalSwiftPackageReference"}
        # 部分 Xcode 版本省略 product.package，通过工程中引用的本地包唯一匹配。
        candidates = {packages[key] for key in graph.app.get("packageReferences", []) if key in packages}
        for key, path in graph.refs.items():
            item = graph.objects[key]
            if path.name == "Package.swift":
                candidates.add(path.parent)
            elif item.get("lastKnownFileType", item.get("explicitFileType")) in ("folder", "wrapper.swift-package"):
                candidates.add(path)
        keys = set()
        for tid in reached:
            keys.update(graph.targets[tid].get("packageProductDependencies", []))
            keys.update(row["productRef"] for row in graph.linked(tid) if row.get("productRef"))
        todo, seen, files = [], set(), set()
        for key in keys:
            item = graph.objects[key]
            ref = item.get("package")
            if ref and ref not in packages:
                continue  # 远程产品即使与本地包重名，也不能借用本地路径。
            todo.extend(self.product([packages[ref]] if ref else candidates, item.get("productName")))
        while todo:
            directory, name = todo.pop()
            if (directory, name) in seen:
                continue
            seen.add((directory, name))
            data = self.describe(directory)
            target = next((t for t in data["targets"] if t["name"] == name), None)
            if not target or target.get("type") not in ("library", "regular"):
                continue
            source = _local(directory, target["path"])
            if not self.component(source) or not source.is_relative_to(directory):
                continue
            for relative in target.get("sources", []):
                path = source / relative
                if (path.is_relative_to(source) and source_scope.eligible(path, self.folder)
                        and path.is_file()):
                    files.add(path)
            # SwiftPM 的 Clang 目标通常只在 sources 列出实现文件，公开头文件归属于 include 目录。
            if target.get("module_type") == "ClangTarget":
                headers = _local(source, target.get("public_headers_path") or "include")
                if self.component(headers) and headers.is_relative_to(source):
                    files.update(p for p in source_scope.walk_sources(headers)
                                 if p.suffix == ".h" and source_scope.eligible(p, self.folder))
            todo.extend((directory, dependency) for dependency in target.get("target_dependencies", []))
            dependencies = [_local(directory, d.get("path")) for d in data.get("dependencies", [])
                            if d.get("type") == "fileSystem"]
            for product in target.get("product_dependencies", []):
                todo.extend(self.product(dependencies, product))
        return files

    def resolve(self, project, settings):
        self.track(project / "project.pbxproj")
        graph = Project(project)
        selected = graph.application(settings["TARGET_NAME"])
        reached = graph.reachable([selected])
        app = graph.members(selected, self.folder, bridging=settings.get("SWIFT_OBJC_BRIDGING_HEADER"))
        files = set(app)
        for tid in reached - {selected}:
            files.update(graph.members(tid, self.folder))
        files.update(self.pods(graph, reached, settings))
        files.update(self.swiftpm(graph, reached))
        # 同一个物理文件同时显式编入未选择的产品时，保留原有的保守排除规则。
        for tid in graph.targets.keys() - reached:
            files.difference_update(graph.members(tid, self.folder, other=True))
        check_inputs(self.base, self.inputs)
        allowed = source_scope.Sources(self.folder, mixed=True, members={p.relative_to(self.folder) for p in files})
        if not any(p.suffix in (".swift", ".m") for p in allowed):
            raise Problem("所选范围中没有可确认归属的 App 或本地业务组件编译文件")
        return dict(inputs=self.inputs, files=sorted(map(str, allowed)),
                    appFiles=sorted(str(p) for p in allowed if self.folder / p in app))
