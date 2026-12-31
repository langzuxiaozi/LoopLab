"""只向选中的开发构建传入编译器视图。无永久 Swift 改写，无工程插件和全局 Xcode 设置。"""
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys

import agent
import site_index
import swift_cache
from common import ROOT, Problem, command, edit_root, read, save, save_bytes, valid_id


def profile(config):
    """只允许 Mac 本地主动登记的浏览入口。手机不能决定读取哪个偏好或追加任意启动开关。"""
    import target_scope
    registration = target_scope.policy(config)
    if registration and not registration.get("sourceOnly"):
        return registration.get("browse") or None
    for row in read(ROOT / "Tools/BrowseProfiles.json", []):
        path = ROOT / row["container"]
        if (str(path) == config.get("container") and row["target"] == config.get("target")
                and row["bundle"] == config.get("bundle")):
            if not all(re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,79}", row[k]) for k in ("key","argument")):
                raise Problem("浏览入口配置无效")
            return row
    return None


def resume_argument(config, browse):
    """一个启动参数只承载一个明确的只读地址。冲突页面不擅自选择。"""
    if not browse:
        return ""
    entry = profile(config)
    if not entry or not isinstance(browse,str) or not re.fullmatch(r"[A-Za-z0-9._~-]{1,180}", browse):
        return ""
    # 已声明页面命名空间的应用只接受根页或其只读子路径，书目是否存在仍由业务自身确认。
    if "routeRoot" in entry and browse.split(".", 1)[0] != entry["routeRoot"]:
        return ""
    return entry["argument"] + "=" + browse


def parse(root, texts, *, uikit=False, diagnostics=None):
    # SwiftSyntax 与正在使用的 Xcode 同源。按工具链路径、版本和辅助程序内容缓存，
    # 不在仓库里分发预编译二进制，也不要求业务应用引入语法解析依赖。
    compiler = Path(command(["xcrun","--find","swiftc"]))
    host = compiler.parent.parent / "lib/swift/host"
    if not (host / "SwiftParser.swiftmodule").exists():
        if diagnostics is not None:
            diagnostics.extend({"missingSwiftParser": 1} for _ in texts)
        return [[] for _ in texts]
    source = ROOT / "Tools/Sites.swift"
    version = command(["xcrun","swiftc","--version"])
    key = hashlib.sha256(source.read_bytes() + str(host).encode() + version.encode()).hexdigest()[:16]
    parser = root / ("sites-" + key)
    if not parser.is_file():
        # 解析器在构建主机上运行。-I 让编译器找到模块，-L 让链接器找到库，
        # -rpath 则把运行时查找路径写进解析器，编译成功并不保证启动时能加载同一套库。
        command(["xcrun","swiftc","-I",host,"-L",host,"-Xlinker","-rpath","-Xlinker",host,
                 "-warnings-as-errors",source,"-o",parser],timeout=120)
    if parser.is_symlink():
        raise Problem("解析工具不能通过符号链接加载")
    # 缓存连同跳过原因一起保存，无论本轮是否输出报告，都能复用相同的解析结果。
    def analyze(batch):
        args = [parser, "--report"]
        if uikit:
            args.append("--uikit")
        return json.loads(command(args, stdin=json.dumps(batch, ensure_ascii=False).encode(), timeout=90))

    result = swift_cache.parse(root, key, texts, uikit, analyze)
    if diagnostics is not None:
        diagnostics.extend(row["skipped"] for row in result)
    return [row["sites"] for row in result]


def _structure(record):
    """结构不包含源码字节位置和展示内容。行号、文字与颜色变化后仍能校验同一声明。"""
    return (*record["owner"], record["constructor"])


def _view_key(path, structure, rank, count):
    # 路径和同组数量一起参与键计算。插入或删除同类兄弟后宁可失配，不让旧序号绑定
    # 到新控件。只输出字母，避免连续数字被截图隐私保护误判成长号码并遮盖目标。
    material = json.dumps([str(path), structure, rank, count], separators=(",", ":")).encode()
    key = hashlib.sha256(material).hexdigest()[:16].translate(
        str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    return f"ll6.{structure[-1]}.{key}"


def transform(path, raw, sites, helper):
    """按升序字节位置单次拼接。保留原行数、注释、插值和原始 CRLF。
    每个安装的索引保留原文件的摘要；客户端传来的 site 在 Mac 上只能查本次索引。
    """
    # 索引要指回编辑器里的原文。只在副本里添加辅助函数，原文摘要就不变，
    # 但下方 _build_flags 计算的编译输入摘要会变，两种摘要不能互换。
    edits, index = [], {}
    digest = hashlib.sha256(raw).hexdigest()
    counts = Counter(_structure(r) for r in sites if "constructor" in r)
    ordinal = Counter()
    # 行的标识修饰符通常排在子控件之后，先按源码偏移建立父子关系。轻量字符串
    # 只保留本文件与本次安装的引用，不能凭相同行号关联其他文件中的重复模板。
    stamps = {r["start"]: hashlib.sha256(f"{path}:{digest}:{r['start']}".encode()).hexdigest()[:16]
              for r in sites}
    parents = {r["start"]: sum(map(len, r["parts"])) for r in sites
               if "constructor" not in r and len(r["parts"]) == 2}
    for record in sorted(sites, key=lambda r:r["start"]):
        start, end, arg = (record[k] for k in ("start","end","argument"))
        creation = "creationType" in record
        word = record["owner"][-1] if creation else record.get("constructor", "accessibilityIdentifier")
        if not 0 <= start < end < arg <= len(raw) or raw[start:end] != word.encode():
            raise Problem("Swift 语法位置已失效，拒绝生成不可信的源码标记")
        # SwiftUI 的 Marker.swift 把 stamp 拆成固定 16 位的 site 和供展示的行号。
        # UIKit 入口直接收短键，行列留给 Mac 根据安装索引核对。
        token = stamps[start]
        stamp = token + str(record["line"])
        entry = dict(file=str(path),line=record["line"],column=record["column"],sha256=digest)
        if creation:
            finish = record["creationEnd"]
            if not arg < finish <= len(raw) or raw[finish-1:finish] != b")":
                raise Problem("Swift UIKit 创建位置已失效")
            # 在文件开头插入注释会改变 site。跨安装比较时另用声明路径和类型生成键，
            # 不依赖原偏移。循环里每次执行仍会得到同一个键，不能据此辨认具体实例。
            material = json.dumps([str(path), record["owner"], record["creationType"]]).encode()
            key = "llswift." + hashlib.sha256(material).hexdigest()[:20].translate(
                str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
            entry.update(language="swift", swiftAnchor="creation", token=word, parts=[key])
            # 只在调用两端插入包装，保持原来的求值时机。附加的 .self 让运行时能够区分
            # 真正的 UIKit 类型与同名工厂函数，单看返回值是否为 UIView 无法区分两者。
            edits.append((arg, arg, b"__llUIKitCreation("))
            callee = record.get("callee", record["creationType"])
            if not re.fullmatch(r"(?:UIKit\.)?UI[A-Za-z]+", callee):
                raise Problem("Swift UIKit 构造名称无效")
            edits.append((finish, finish, f', {callee}.self, "{token}", "{key}")'.encode()))
        elif "constructor" in record:
            structure = _structure(record)
            ordinal[structure] += 1
            key = _view_key(path, structure, ordinal[structure], counts[structure])
            entry.update(parts=[key], constructor=word)
            if "row" in record:
                # 透明标记携带父行 site，由运行时匹配该行已经计算好的标识值。
                # 不把数据模型、业务表达式或原始行号拼成身份。缺失对应标识时跳过插桩。
                row = record["row"]
                if type(row) is not int or row not in parents:
                    continue
                entry["row"] = stamps[row]
                # 记录前后缀的总标量数，以便在设备端排除动态部分为空的父行标识。
                key += f":{stamps[row]}:{parents[row]}"
            edits.append((arg, arg, f'.__ll6View("{stamp}", "{key}")'.encode()))
        else:
            # 保留原方法名与首个实参之间的左括号和注释。在首个实参前插入 stamp，
            # 原有插值仍只求值一次，__ll5ID 会同时用这个值设置业务 ID 和透明标记。
            entry["parts"] = record["parts"]
            edits.append((start, arg, b"__ll5ID" + raw[end:arg] + f'"{stamp}", '.encode()))
        index[token] = entry

    # 构造表达式可以嵌套带显式 ID 的子控件。按实际写入偏移排序后拼接一次，
    # 不替换整个构造表达式，避免抹掉子控件的定位或重复求值业务闭包。
    parts, offset = [], 0
    for start, end, data in sorted(edits):
        if start < offset:
            raise Problem("Swift 定位标记发生重叠，已停止开发构建")
        parts.extend([raw[offset:start], data])
        offset = end
    parts.extend([raw[offset:], b"\n"])
    if any("creationType" not in r for r in sites):
        parts.append(helper)
    if any("creationType" in r for r in sites):
        # 两组辅助函数都是文件私有的，必须追加到调用它们的同一份虚拟源码。
        # 一个文件里多个构造调用共用一份定义，SwiftUI 与 UIKit 混写时则需要两组。
        parts.extend([b"\n", (ROOT / "Tools/UIKitMarker.swift").read_bytes()])
    return b"".join(parts), index


def _parsed_views(folder, root, files=None, *, skipped=None):
    """限制一次送入 SwiftSyntax 的源码量。只解析 Swift，按路径排序使分批不影响映射摘要。"""
    batch, size = [], 0
    # 先判断 files 是否来自宿主登记，再做旧版目录回退。否则一旦扫描得到文件，
    # 仅靠环境变量就可能对未经成员核验的 Swift 文件启用创建定位。
    uikit = files is not None and os.environ.get("LOOPLAB_SWIFT_UIKIT_CREATION") == "1"
    if files is None:
        files = agent.sources(folder)

    def parsed():
        texts = [text for _, text in batch]
        if uikit:
            diagnostics = [] if skipped is not None else None
            sites = parse(root, texts, uikit=True, diagnostics=diagnostics)
            for (path, _), reasons in zip(batch, diagnostics or []):
                skipped[path].update(reasons)
        else:
            sites = parse(root, texts)
        # Swift 端按输入顺序逐文件返回，空结果也要占位。zip 会静默截断较长的一侧，
        # 缺一项就可能把后面所有文件的语法坐标配给前一个文件。
        if len(sites) != len(batch):
            raise Problem("Swift 解析结果不完整，拒绝错配定位")
        return zip(batch, sites)

    for path in sorted(files):
        if path.suffix != ".swift":
            continue
        text = files[path]
        if "SwiftUI" not in text and not (uikit and "UIKit" in text):
            if uikit and skipped is not None:
                skipped[path]["noFullUIKitImport"] += 1
            continue
        count = len(text.encode())
        if batch and (len(batch) >= 64 or size + count > 2 * 1024 * 1024):
            yield from parsed()
            batch, size = [], 0
        batch.append((path, text))
        size += count
    if batch:
        yield from parsed()


def _compiler_paths(mapping, settings, digest):
    """为同一份已授权源码补齐 Xcode 实际传给编译器的绝对路径。"""
    # Xcode 可能把 /private/tmp 拼写成 /tmp。VFS 按路径匹配，实际指向相同文件
    # 仍不足以命中。常规工程的 SRCROOT 已是物理路径，直接退出，不逐个访问磁盘。
    source = Path(settings.get("SRCROOT") or settings.get("PROJECT_DIR") or ".")
    if not source.is_absolute() or ".." in source.parts:
        return
    physical = source.resolve(strict=True)
    if physical == source:
        return
    aliases = []
    for row in mapping:
        original = Path(row["name"])
        if not original.is_relative_to(physical):
            continue
        # 只对已在映射中的文件增加别名，不扫描或登记其他源码。路径在构建期间
        # 发生重定向时拒绝继续，不能把替身内容投到另一个文件上。
        alias = source / original.relative_to(physical)
        if alias.resolve(strict=True) != original:
            raise Problem("Xcode 源码路径已变化，已停止生成映射")
        aliases.append(dict(row, name=str(alias)))
        # 即使文件本身未变，新增或移除别名也需要使旧的编译缓存失效。
        digest.update(b"vfs-alias\0" + str(alias).encode() + b"\0")
    mapping.extend(aliases)


def _coverage(root, build, selected, languages, skipped, entries, outcome):
    """以启用语言的宿主文件数为分母，包括无构造语句和未配置 OC 参数的文件。"""
    # 这里统计映射中的静态声明。一条声明可能从未执行，也可能在循环里创建一屏控件。
    # complete 只说明映射阶段走完，编译、安装和运行时是否采用标记还要分别确认。
    hits = Counter(e["file"] for e in entries.values()
                   if e.get("swiftAnchor") == "creation" or e.get("objcAnchor") == "creation")
    files = {}
    totals = Counter()
    for path in sorted(selected if selected is not None else ()):
        if path.suffix not in languages:
            continue
        reasons = skipped[path]
        count = hits[str(path)]
        if not count and not reasons:
            reasons["noSupportedCreation" if outcome == "complete" else "incomplete"] += 1
        totals.update(reasons)
        files[str(path)] = dict(anchors=count, skipped=reasons)
    covered = sum(row["anchors"] > 0 for row in files.values())
    report = dict(build=build, outcome=outcome, files=files, skipped=totals,
                  anchors=sum(hits.values()), coveredFiles=covered, totalFiles=len(files))
    destination = root / "creation-coverage.json"
    save(destination, report)
    print(f"UIKit 创建定位 {outcome}，{report['anchors']} 个锚点，"
          f"覆盖 {covered}/{len(files)} 个宿主文件，报告 {destination}", file=sys.stderr)


def swift_flags(config, settings, root, build):
    """LLVM VFS 只覆盖授权的宿主 Swift 和 Objective-C 文件，其他 Target 保留原参数。"""
    languages = set()
    if os.environ.get("LOOPLAB_SWIFT_UIKIT_CREATION") == "1":
        languages.add(".swift")
    if os.environ.get("LOOPLAB_OBJC_AST_ARGUMENTS"):
        languages.add(".m")
    skipped = defaultdict(Counter) if languages else None
    entries = {}
    selected = None
    outcome = "failed"
    try:
        if not config.get("sourceRoot"):
            outcome = "noSourceRoot"
            return []
        import target_scope
        selected = target_scope.scoped_sources(config, app_only=True)
        flags = _build_flags(edit_root(config), settings, root, build, selected, entries, skipped)
        outcome = "complete" if selected is not None else "unregistered"
        return flags
    finally:
        if languages:
            _coverage(root, build, selected, languages, skipped, entries, outcome)


def _build_flags(folder, settings, root, build, selected, entries, skipped):
    inputs = _parsed_views(folder, root, selected, skipped=skipped)
    helper = (ROOT / "Tools/Marker.swift").read_bytes()
    mapping = []
    # Xcode 跟踪原 Swift 文件和编译参数，但不保证跟踪 VFS 映射背后的替身文件。
    # 逐文件计入实际送给编译器的完整内容，覆盖解析器更新、辅助定义更新和标记变化。
    # 路径以 NUL 分隔，后接固定长度的内容摘要。只保留一个滚动摘要，不拼接整份工程。
    inputs_digest = hashlib.sha256()
    out = root / "mapped"
    for (path, text), locations in inputs:
        if not locations:
            continue
        raw = text.encode()
        content, index = transform(path,raw,locations,helper)
        if entries.keys() & index.keys():
            raise Problem("重复的源码索引，请核对工程文件")
        entries.update(index)
        original = folder / path
        if original.resolve()!=original or original.read_bytes()!=raw:
            raise Problem("构建期间业务源码已变化，已停止生成映射")
        # 与输入文件同名且相对目录相同，调试诊断仍能对齐。仅保存当前版本的一份替身。
        copy = out / path
        if copy.resolve() != copy:
            raise Problem("临时映射目录不可使用链接")
        if not copy.is_file() or copy.read_bytes()!=content:
            save_bytes(copy,content)
        mapping.append({"type":"file","name":str(original),"external-contents":str(copy)})
        inputs_digest.update(str(original).encode() + b"\0")
        inputs_digest.update(hashlib.sha256(content).digest())
    import objc_sites
    # 实验性 AST 仅显式启用，保持原构建的默认行为和依赖不变。
    import objc_creation
    ast_arguments = objc_creation.configured() if selected is not None else None
    creation_definitions = {}
    objc = selected is not None and objc_sites.maps(folder, selected, out, entries, mapping, inputs_digest,
                                                    ast_arguments=ast_arguments,
                                                    creation_definitions=creation_definitions, skipped=skipped)
    if not entries:
        return []
    if not valid_id(build):
        raise Problem("缺少本次构建标识")
    _compiler_paths(mapping, settings, inputs_digest)
    # 先校验并发布安装索引。容量超过上限时提前停止，避免安装后无法复核来源。
    site_index.write(root, build, entries)
    # 历史标注按安装号回查上面的索引。本次编译只需一张当前映射表，name 保留
    # 编译命令中的路径，external-contents 指向副本，避免把缓存路径当成源码位置。
    overlay = root / "swift-map.json"
    save(overlay,{"version":0,"use-external-names":False,"roots":mapping})
    scope = settings["LOOPLAB_SCOPE"]
    # 无安全可替换的 Objective-C 语句时不创建或加载宏头文件，也不改动 Clang 参数。
    if creation_definitions:
        header = objc_sites.write_header(root, entries, inputs_digest, creation_definitions)
    else:
        header = objc_sites.write_header(root, entries, inputs_digest) if objc else None
    # 编译条件仅作为所选 App 的输入标记，无需给工程增加文件或清理整个 DerivedData。
    # 它与安装 UUID 无关。同一映射的重复安装仍能命中缓存，其他 Target 保留原参数。
    fingerprint = "LOOPLAB_VFS_" + inputs_digest.hexdigest()
    flags = [f'LL_SWIFT_{scope}=-vfsoverlay "{overlay}" -D{fingerprint}',
            'OTHER_SWIFT_FLAGS=$(inherited) $(LL_SWIFT_$(LOOPLAB_SCOPE))']

    if header is not None:
        # Xcode 通过第一个 -include 让 Clang 查找工程生成的 .gch。若在它前面插入
        # 普通头文件，Clang 会把后面的 PCH 当作文本路径打开。定位器只需要宏定义，
        # 使用独立的 -imacros 通道，不抢占项目的首个 -include，也不覆盖 PCH 配置。
        flags += [f'LL_CLANG_{scope}=-ivfsoverlay "{overlay}" -imacros "{header}" -D{fingerprint}=1',
                  'OTHER_CFLAGS=$(inherited) $(LL_CLANG_$(LOOPLAB_SCOPE))']
    return flags
