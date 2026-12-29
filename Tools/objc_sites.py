"""只在目标的 Clang 虚拟文件视图内为直接赋值附加构建标记，不改磁盘业务代码。"""
import hashlib
import re

from common import Problem, save_bytes

# 只接受单独一行、简单局部变量、ASCII 静态标识或固定前缀拼接变量。
# 跳过宏、注释和字符串中的代码示例，不复制右值表达式，避免求值两次。
_STATEMENT = re.compile(
    rb'(?m)^[ \t]*(?P<statement>(?P<view>[A-Za-z_]\w*)\.(?P<member>accessibilityIdentifier)'
    rb'[ \t]*=[ \t]*(?P<value>@"(?P<literal>[A-Za-z][A-Za-z0-9_.-]{1,150})"|'
    rb'\[@"(?P<prefix>[A-Za-z][A-Za-z0-9_.-]{2,96})"[ \t]+stringByAppendingString:[ \t]*[A-Za-z_]\w*\])'
    rb'[ \t]*;)[ \t]*(?://[^\n]*)?\r?$')
_IGNORED = re.compile(rb'//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'', re.S)


def _macro(site):
    # 每个位置使用自己的宏名，避免把常见业务标识符变成整个 Target 的函数式宏。
    # 名字只来自本机生成的十六进制索引，不将源码、字符串或文件名拼入宏定义。
    return b"LLB_" + site.encode("ascii")


def _replacement(match, site):
    """严格限定在原赋值语句的字节区间，缩短的部分留在分号前，避免产生行尾空格。"""
    view = match["view"]
    if view == b"super":
        # super 可以作为消息接收者，但不能作为普通对象传给绑定函数。
        return None
    call = _macro(site) + b"(" + view + b"," + match["value"] + b")"
    width = len(match["statement"]) - 1
    if len(call) > width or b"\n" in call or b"\r" in call:
        return None
    return call.ljust(width) + b";"


def write_header(root, entries, digest, creation_definitions=None):
    """真正的赋值和绑定在预处理器展开时生成，依赖扫描看到的 .m 文件偏移保持原样。"""
    header = root / "LoopLabObjCSites.h"
    if header.resolve() != header:
        raise Problem("临时定位头文件不能通过链接写入")
    # -imacros 只保留宏定义。将函数声明随宏一起展开，避免普通声明被预处理器丢弃。
    # 纯 C 和 C++ 不需要任何定义。若 .m 被工程指定为 Objective-C++，块作用域
    # 不能声明 extern "C"，用 Apple 平台的 C 符号名连接到 Swift 的 @_cdecl 入口。
    content = bytearray(b"""#if defined(__OBJC__)
#ifdef __cplusplus
#define LOOPLAB_OBJC_BIND_SYMBOL __asm__("_LoopLabBindView")
#else
#define LOOPLAB_OBJC_BIND_SYMBOL
#endif
#if __has_feature(objc_arc)
#define LOOPLAB_OBJC_VIEW_PTR(v) ((__bridge const void *)(v))
#else
#define LOOPLAB_OBJC_VIEW_PTR(v) ((const void *)(v))
#endif
""")
    # 先执行原赋值，再让 Swift 从视图读回当前 ID。复用单元格换了 ID 时，
    # 采集器可以拿保存的值和当前值比对。__bridge 只借用对象，Swift 侧不接管所有权。
    # 只在真正执行定位语句时使用绑定入口。原始右值求值一次，外层 if/else 仍只包含一条语句。
    content.extend(b"#define LOOPLAB_OBJC_SET_AND_BIND(v, value, site) do { "
                   b"extern void LoopLabBindView(const void *, const char *) LOOPLAB_OBJC_BIND_SYMBOL; "
                   b"(v).accessibilityIdentifier = (value); "
                   b"LoopLabBindView(LOOPLAB_OBJC_VIEW_PTR(v), (site)); } while (0)\n")
    for site, entry in entries.items():
        if entry.get("language") != "objc" or entry.get("objcAnchor") == "creation":
            continue
        if not re.fullmatch(r"[0-9a-f]{16}", site):
            raise Problem("Objective-C 定位索引格式无效")
        content.extend(b"#define " + _macro(site) + b'(v, value) LOOPLAB_OBJC_SET_AND_BIND((v), (value), "'
                       + site.encode("ascii") + b'")\n')
    if creation_definitions:
        content.extend(b"""#ifdef __cplusplus
#define LOOPLAB_OBJC_CREATION_SYMBOL __asm__("_LoopLabBindCreation")
#else
#define LOOPLAB_OBJC_CREATION_SYMBOL
#endif
""")
    for site, definition in sorted((creation_definitions or {}).items()):
        if entries.get(site, {}).get("objcAnchor") != "creation":
            raise Problem("OC 创建宏与索引不符")
        content.extend(definition)
    content.extend(b"#endif\n")
    # 宏实现变化也必须使 Xcode 重新编译。相同输入复用头文件，避免只因时间戳变化失去缓存。
    digest.update(b"objc-header\0" + hashlib.sha256(content).digest())
    if not header.is_file() or header.read_bytes() != content:
        save_bytes(header, content)
    return header


def transform(path, raw):
    # 独立成行的赋值也可能落在多行注释中。匹配结果和忽略区间都按偏移递增，
    # 只向前移动区间游标即可排除这些假命中，不必为每条语句重扫整个文件。
    spans = iter(_IGNORED.finditer(raw))
    token = next(spans, None)
    entries, mapped = {}, None
    digest = hashlib.sha256(raw).hexdigest()
    previous, line = 0, 1
    for match in _STATEMENT.finditer(raw):
        begin, end = match.span("statement")
        while token and token.end() <= begin:
            token = next(spans, None)
        if token and token.start() <= begin:
            continue
        if match.start():
            # 续行宏、续行注释以及跨行属性访问都不属于独立赋值。兼容 CRLF 和反斜杠后的空白。
            last = match.start() - 1
            prior = raw[raw.rfind(b"\n", 0, last) + 1:last].rstrip(b" \t\r")
            if prior.endswith((b"\\", b"??/", b".", b"->")):
                continue
        site = hashlib.sha256(f"objc/{path}/{digest}/{begin}".encode()).hexdigest()[:16]
        replacement = _replacement(match, site)
        if replacement is None or len(replacement) != end - begin:
            # 不给未替换的语句发放运行时位置。原文仍可由 source_locations 静态检索。
            continue
        if mapped is None:
            mapped = bytearray(raw)
        mapped[begin:end] = replacement
        line += raw.count(b"\n",previous,begin)
        previous = begin
        # site 用语句起点区分记录，列号指向 accessibilityIdentifier 这个词。动态标识
        # 只记录固定前缀和空后缀，实际商品编号要等到单元格配置时才能读到。
        column = match.start("member") - match.start() + 1
        parts = [match["literal"].decode()] if match["literal"] else [match["prefix"].decode(), ""]
        entries[site] = dict(file=str(path), line=line, column=column, sha256=digest, parts=parts, language="objc")
    return (bytes(mapped) if mapped is not None else raw), entries


def maps(folder, files, out, entries, mapping, digest, *, ast_arguments=None, creation_definitions=None, skipped=None):
    count = 0
    # 迭代宿主清单，再按相对路径取解析参数。参数文件不能借机增加新的编译成员，
    # 未提供参数的 .m 文件仍可走原有显式 ID 路径。
    for path in sorted(files):
        if path.suffix != ".m":
            continue
        raw = files[path].encode()
        content, index = transform(path, raw)
        reasons = skipped[path] if skipped is not None else None
        if ast_arguments is not None and str(path) not in ast_arguments and reasons is not None:
            reasons["missingArguments"] += 1
        if ast_arguments is not None and str(path) in ast_arguments:
            import objc_creation
            try:
                # 把原文交给 Clang。若传入上面的 content，显式 ID 已变成宏调用，
                # 此时宏头还没生成，解析器可能连原本合法的赋值都无法理解。
                changed, creations, definitions = objc_creation.transform(
                    path, raw, folder / path, ast_arguments[str(path)], skipped=reasons)
            except Problem:
                if reasons is not None:
                    reasons["clangError"] += 1
                raise
            # 两种等长变换只允许落在互不重叠的源码字节上。
            merged = bytearray(content)
            for i, (old, new) in enumerate(zip(raw, changed)):
                if old != new:
                    if content[i] != old:
                        raise Problem("OC 创建标记与显式标记重叠")
                    merged[i] = new
            if index.keys() & creations.keys() or creation_definitions is None:
                raise Problem("OC 创建索引配置无效")
            content = bytes(merged)
            index.update(creations)
            creation_definitions.update(definitions)
        if not index:
            continue
        source, copy = folder / path, out / path
        if (source.resolve() != source or source.read_bytes()!=raw or copy.resolve()!=copy
                or entries.keys() & index.keys()):
            raise Problem("Objective-C 映射源已变化或标记冲突")
        entries.update(index)
        if not copy.is_file() or copy.read_bytes()!=content:
            save_bytes(copy, content)
        mapping.append({"type":"file","name":str(source),"external-contents":str(copy)})
        digest.update(str(source).encode()+b"\0"+hashlib.sha256(content).digest())
        count += 1
    return count
