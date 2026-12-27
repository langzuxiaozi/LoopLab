"""只读解析工程入口。持久缓存仅保存已核对的 App 产品，不保存完整构建变量或源码。"""
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import time
import xml.etree.ElementTree as ET

import common
from target_scope import Project
import xcode


def _workspace(container):
    """沿工作区实际引用查找工程，不递归扫描仓库。未知引用交给 Xcode，不能猜测同名文件。"""
    if container.suffix == ".xcodeproj":
        return {container}
    base = container.parent
    projects = set()
    data = container / "contents.xcworkspacedata"
    if data.resolve() != data:
        raise ValueError("工作区使用了链接")
    pending = [(ET.parse(data).getroot(), base)]
    while pending:
        node, parent = pending.pop()
        for child in node:
            origin, _, name = child.get("location", "group:").partition(":")
            if origin not in ("group", "container", "absolute", "self"):
                raise ValueError("未知工作区引用")
            path = Path(os.path.normpath((parent if origin == "group" else base) / name))
            if child.tag == "Group":
                pending.append((child, path))
            elif child.tag == "FileRef" and path.suffix == ".xcodeproj":
                if not path.is_relative_to(base) or path.resolve() != path:
                    raise ValueError("工程不在工作区内")
                # CocoaPods 的安装工程不属于可编辑 App。只需跟踪其配置，不展开成千上万个依赖文件。
                if path.parts[-2:] != ("Pods", "Pods.xcodeproj"):
                    projects.add(path)
    if not projects:
        raise ValueError("未找到可解析的工程")
    return projects


class Index:
    """每次预览只解析一次宿主 PBX。加速路径失败时不影响正常 Xcode 查询。"""
    def __init__(self, container):
        self.base = container.parent
        self.container = container
        self.projects = {}
        self.apps = set()
        self.schemes = set()
        self.nonapps = set()
        self.complete = False
        self.cacheable = True
        self.inputs = {}
        try:
            owners = _workspace(container)
            for path in sorted(owners):
                self.track(path / "project.pbxproj")
                graph = self.projects[path] = Project(path)
                self.apps.update(t["name"] for t in graph.targets.values() if t.get("productType") == xcode.APP)
                # 签名、Bundle ID 可能经 xcconfig 继承。嵌套 include 也必须参与失效判断。
                for ref in graph.refs.values():
                    if ref.suffix == ".xcconfig":
                        self.config(ref)
            if not self.apps:
                raise ValueError("无法静态确定 App")
            for rel in ("contents.xcworkspacedata", "xcshareddata/swiftpm/Package.resolved"):
                self.track(container / rel)
            for rel in ("Podfile.lock", "Pods/Manifest.lock", "Pods/Pods.xcodeproj/project.pbxproj",
                        "Package.swift", "Package.resolved"):
                self.track(self.base / rel)
            launched = set()
            for owner in sorted(owners | {container}):
                for rel in ("xcshareddata/xcschemes", "xcuserdata/" + getpass.getuser() + ".xcuserdatad/xcschemes"):
                    directory = owner / rel
                    self.track(directory)
                    if directory.resolve() != directory:
                        raise ValueError("方案目录使用了链接")
                    for file in directory.glob("*.xcscheme"):
                        self.track(file)
                        if file.resolve() != file or file.stat().st_size > 1024 * 1024:
                            raise ValueError("无法核对方案")
                        scheme = ET.parse(file)
                        refs = scheme.findall("./BuildAction/BuildActionEntries/BuildActionEntry/BuildableReference")
                        run = scheme.findall("./LaunchAction/BuildableProductRunnable/BuildableReference")
                        names = {ref.get("BlueprintName") for ref in refs + run}
                        if names & self.apps or any(ref.get("BuildableName", "").endswith(".app") for ref in refs + run):
                            self.schemes.add(file.stem)
                            # 多 App 共建时只有 Run 产品算已覆盖，其他 App 可能有独立的自动方案。
                            launched.update(ref.get("BlueprintName") for ref in run)
                        elif refs and all(ref.get("BuildableName", "").endswith(
                                (".framework", ".a", ".xctest", ".dylib", ".appex")) for ref in refs):
                            self.nonapps.add(file.stem)
                        # 纯归档、聚合和空方案都可能没有 BuildableReference。
                        # 不因此丢掉其他已解析 App，也不会把它们当作可启动应用。
            self.complete = self.apps <= launched and not self.schemes.intersection(self.nonapps)
        except (OSError, KeyError, TypeError, ValueError, ET.ParseError, common.Problem):
            self.cacheable = False
            self.apps.clear()
            self.schemes.clear()
            self.nonapps.clear()

    def track(self, path):
        """只检查构建输入的文件身份，新增、替换、删除和原地修改都要使缓存失效。"""
        if not path.is_relative_to(self.base) or path.resolve() != path:
            self.cacheable = False
            return
        try:
            st = path.stat()
            identity = (st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            identity = None
        self.inputs[str(path)] = identity

    def config(self, path):
        pending = [path]
        while pending and self.cacheable:
            item = pending.pop()
            if str(item) in self.inputs:
                continue
            self.track(item)
            if not self.cacheable or not item.is_file():
                continue
            for line in item.read_text("utf-8").splitlines():
                if not line.lstrip().startswith("#include"):
                    continue
                match = re.match(r'^\s*#include\??\s+"([^"$]+)"', line)
                if not match:
                    self.cacheable = False
                    return
                pending.append(Path(os.path.normpath(item.parent / match[1])))

    def fallback(self):
        """只在缺少共享方案、存在自动方案或元数据不完整时请 Xcode 枚举一次。"""
        names = {s for s in xcode.inspect(str(self.container))["schemes"] if s.strip() and not s.startswith("-")}
        candidates = names & (self.schemes | self.apps)
        return sorted(candidates if candidates and self.apps else names - self.nonapps)


class PreviewCache:
    """按容器、平台、设备隔离的本机预览。手动刷新绕过读取，写入仍用原子替换。"""
    fields = ("PRODUCT_BUNDLE_IDENTIFIER", "PROJECT_FILE_PATH", "TARGET_NAME", "DEVELOPMENT_TEAM",
              "SWIFT_OBJC_BRIDGING_HEADER", "PODS_ROOT", "PODS_PODFILE_DIR_PATH")

    def __init__(self, index, args):
        # 旧版预览曾强制整个 Scheme 使用 iOS SDK，不能复用其跨平台产品列表。
        key = ["destination-sdk-v1", str(index.container), args.platform, args.device,
               os.environ.get("DEVELOPER_DIR", "")]
        name = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:32]
        self.file = common.HOME / "discovery-cache" / (name + ".json")
        self.enabled = (getattr(args, "cache", False) and index.cacheable and
                        not self.file.is_relative_to(index.base) and self.file.resolve() == self.file)
        self.signature = hashlib.sha256(json.dumps(index.inputs, sort_keys=True).encode()).hexdigest()
        self.data = {}
        if not self.enabled or getattr(args, "refresh", False):
            return
        try:
            row = common.read(self.file, {})
            if (row.get("version") == 1 and row.get("signature") == self.signature
                    and 0 <= time.time() - row["time"] < 86400
                    and isinstance(row["names"], list)
                    and all(isinstance(s, str) and s and not s.startswith("-") for s in row["names"])
                    and isinstance(row["products"], dict) and isinstance(row["scheme"], str)
                    and bool(row["products"]) == bool(row["scheme"])
                    and all(isinstance(b, dict) and b.get("TARGET_NAME") == name and b.get("PRODUCT_BUNDLE_IDENTIFIER")
                            and all(isinstance(value, str) for value in b.values())
                            and Path(b["PROJECT_FILE_PATH"]) in index.projects for name, b in row["products"].items())):
                self.data = row
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # 缓存损坏或被并发清理时重新查询，不能影响登记和队列。

    def store(self, names, scheme="", products=None):
        # 多应用场景先缓存 Xcode 枚举结果。用户选中方案后合并产品，下次打开不必再执行 -list。
        if not self.enabled or (scheme and not products):
            return
        filtered = {name: {key: b[key] for key in self.fields if key in b} for name, b in (products or {}).items()}
        try:
            common.save(self.file, dict(version=1, signature=self.signature, time=time.time(),
                                        names=names, scheme=scheme, products=filtered))
        except (OSError, common.Problem):
            pass  # 无法写入预览缓存时仍正常返回本次实际结果。
