"""实验性 OC 创建定位器：由 libclang 证明局部声明和成员变量赋值，不猜测任意表达式。
仅显式启用；未能解析 TU 时拒绝注入。原业务文件、AX 标识不变。
"""
import base64
from bisect import bisect_left
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re

from common import Problem

# 第一版刻意只处理独立、单行、直接 new 或 alloc/init 声明。语法完整合法
# 由 AST 进一步验证；正则只负责限制重写范围，不替代语义分析。
_SAFE = re.compile(rb'(?:(?P<type>[A-Za-z_]\w*)[ \t]*\*[ \t]*)?(?P<name>[A-Za-z_]\w*)[ \t]*=[ \t]*(?:\[(?P<new>[A-Za-z_]\w*)[ \t]+new\]|\[\[(?P<alloc>[A-Za-z_]\w*)[ \t]+alloc\][ \t]+init\])[ \t]*;')
_ID = str.maketrans("0123456789abcdef", "abcdefghijklmnop")


def _digest(value):
    return hashlib.sha256(value).hexdigest()


def configured():
    """本机可选的真实 TU 参数清单；不执行编译命令，不读取其他工程。"""
    path = os.environ.get("LOOPLAB_OBJC_AST_ARGUMENTS")
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError) as error:
        raise Problem("无法读取 OC AST 参数清单") from error
    if not isinstance(data, dict):
        raise Problem("OC AST 参数清单必须是文件到参数数组的映射")
    return data


def _kind(cursor):
    """兼容已知的 Clang 属性枚举缺口，任何未知的语法节点仍须中止本次映射。"""
    try:
        return cursor.kind
    except ValueError as error:
        # libclang 18 能产生 CXCursor_ObjCRootClass (Index.h 中的 431)，其 Python
        # 绑定却可能没有这个枚举。它只标记根类，不会声明局部变量或描述父类引用。
        # 仅在解码失败时读取原始编号，不能跳过未知声明，否则可能漏计同名变量。
        if getattr(cursor, "_kind_id", None) == 431:
            return None
        raise Problem("OC AST 存在无法识别的节点，请核对 libclang 与 Python 绑定版本") from error


def _is_view(cursor, c):
    # 沿变量所指向的类查父类定义。只看到 @class 前向声明时可能拿不到父类，
    # 这时即使类名以 View 结尾也不能断言它能作为 UIView 绑定。
    declaration = cursor.type.get_pointee().get_declaration()
    seen = set()
    while declaration and _kind(declaration) == c.CursorKind.OBJC_INTERFACE_DECL:
        name = declaration.spelling
        if name == "UIView":
            return True
        if name in seen:
            return False
        seen.add(name)
        definition = declaration.get_definition() or declaration
        parents = [x.referenced for x in definition.get_children()
                   if _kind(x) == c.CursorKind.OBJC_SUPER_CLASS_REF]
        if len(parents) != 1:
            return False
        declaration = parents[0]
    return False


def _validate(arguments):
    # 限定解析所需选项，避免将源文件、响应文件、插件或输出参数交给驱动程序。
    if not isinstance(arguments, list) or not all(
            isinstance(a, str) and a and not a.startswith("@") and "\0" not in a for a in arguments):
        raise Problem("OC AST 参数无效")
    options = iter(arguments)
    for arg in options:
        if arg in ("-x", "-target", "-arch", "-isysroot", "-I", "-F", "-D", "-U",
                   "-isystem", "-iquote", "-iframework", "-include", "-include-pch", "-imacros"):
            value = next(options, "")
            if value and not value.startswith("-") and (arg != "-x" or value == "objective-c"):
                continue
        elif arg in ("-fobjc-arc", "-fno-objc-arc", "-fobjc-weak", "-fblocks", "-fmodules",
                     "-fobjc-exceptions", "-fexceptions", "-fno-modules", "-nostdinc"):
            continue
        elif arg.startswith(("-I", "-F", "-D", "-U", "--target=", "-std=", "-fobjc-runtime=",
                             "-fmodule-map-file=", "-fmodules-cache-path=", "-miphoneos-version-min=")):
            continue
        raise Problem("OC AST 参数含不允许或不完整的选项")


def declarations(path, raw, filename, arguments, *, skipped=None):
    """返回安全创建语句的字节范围和原始源码锚点。跨作用域同名时不猜测。"""
    try:
        from clang import cindex as c
    except ImportError as error:
        raise Problem("OC AST 实验需要与 libclang 匹配的 Python clang bindings") from error
    library = os.environ.get("LOOPLAB_LIBCLANG")
    if library and not c.Config.loaded:
        c.Config.set_library_file(library)
    # 头文件搜索路径和宏定义会决定 Clang 看到哪段代码。此处只核对允许的参数形式，
    # 漏传一个 -D 可能选中另一个条件分支且没有诊断，仍需按当前目标逐文件提供参数。
    _validate(arguments)
    filename = str(Path(filename).resolve())
    try:
        index = c.Index.create()
        # 用真实文件名解析相对头文件，用 unsaved_files 固定主文件的字节快照，
        # 让后面按 AST 偏移切出的语句和计算摘要的原文一致。详细预处理记录用于排查宏。
        tu = index.parse(filename, args=arguments, unsaved_files=[(filename, raw)],
                         options=c.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD)
    except Exception as error:
        raise Problem("OC AST 无法解析当前文件") from error
    if any(d.severity >= c.Diagnostic.Error for d in tu.diagnostics):
        raise Problem("OC AST 缺少正确的编译上下文，拒绝注入")
    # 原始文本看似直接调用时，选择子、类型或变量也可能是宏。
    macros = sorted(node.location.offset for node in tu.cursor.get_children()
                    if _kind(node) == c.CursorKind.MACRO_INSTANTIATION and node.location.file
                    and node.location.file.name == filename)
    macros.append(len(raw))
    locals_seen = Counter()
    proposed = []
    digest = _digest(raw)

    def skip(reason):
        if skipped is not None:
            skipped[reason] += 1

    def inspect(cursor, owner):
        # ARC 会在赋值表达式外加一层临时清理节点。只从复合语句的直接子项进入。
        local = _kind(cursor) == c.CursorKind.DECL_STMT
        if local:
            children = list(cursor.get_children())
            if len(children) != 1 or _kind(children[0]) != c.CursorKind.VAR_DECL:
                return
            var = children[0]
        else:
            while _kind(cursor) == c.CursorKind.UNEXPOSED_EXPR:
                children = list(cursor.get_children())
                if len(children) != 1:
                    return
                cursor = children[0]
            if _kind(cursor) != c.CursorKind.BINARY_OPERATOR:
                return
            children = list(cursor.get_children())
            if len(children) != 2 or _kind(children[0]) != c.CursorKind.MEMBER_REF_EXPR:
                return
            var = children[0]
            # _priceLabel 也可能是遮住同名实例变量的局部变量。沿引用找到声明，
            # 再用下方的整句匹配排除属性写入等可能触发自定义 setter 的形式。
            if not var.referenced or _kind(var.referenced) != c.CursorKind.OBJC_IVAR_DECL:
                return

        extent = cursor.extent
        if not (extent.start.file and extent.end.file and
                extent.start.file.name == filename == extent.end.file.name):
            return
        begin, end = extent.start.offset, extent.end.offset
        if not local:
            # 局部声明节点的范围包含分号，赋值表达式通常在右值处结束。把分号纳入
            # 替换区间，紧凑写法才有足够空间容纳宏名，并保留原语句的结束位置。
            terminator = re.compile(rb"[ \t]*;").match(raw, end)
            if not terminator:
                return
            end = terminator.end()
        statement = raw[begin:end]
        match = _SAFE.fullmatch(statement)
        if not match or bool(match["type"]) != local:
            return
        # 二分找到从 begin 起的首个宏展开点，落在 [begin, end) 内就跳过。
        # 末尾的文件长度充当哨兵。即使后面再没有宏，二分返回的下标仍然有效。
        if raw[raw.rfind(b"\n", 0, begin)+1:begin].strip() or macros[bisect_left(macros, begin)] < end:
            skip("macroOrContext")
            return
        constructed = match["new"] or match["alloc"]
        if (var.spelling.encode() != match["name"] or not _is_view(var, c)
                or var.type.get_pointee().get_declaration().spelling.encode() != constructed
                or (local and match["type"] != constructed)):
            skip("unverifiedViewType")
            return
        variable = match["name"].decode()
        if not local:
            locals_seen[owner, variable] += 1
        # owner 是方法的 USR，同名局部变量可分属不同类或方法。结构键另区分局部变量
        # 和实例变量。site 则绑定当前文件版本的语句起点，编辑器跳转时用变量名的偏移。
        identity = variable if local else "ivar:" + variable
        stable = _digest(f"{path}/{owner}/{identity}".encode())[:20].translate(_ID)
        site = _digest(f"objc-creation/{path}/{digest}/{begin}".encode())[:16]
        token_offset = begin + match.start("name")
        name = "llobjc." + stable
        # 紧凑赋值如 _v=[UIView new]; 也要保持字节长度，Base32 保留完整的 64 位 site。
        macro = (("LLC_" + site).encode() if local else
                 b"LL" + base64.b32encode(bytes.fromhex(site)).rstrip(b"="))
        if len(macro) + 1 > end - begin:
            skip("shortStatement")
            return
        entry = dict(file=str(path), line=raw.count(b"\n", 0, token_offset)+1,
                     column=token_offset-raw.rfind(b"\n", 0, token_offset),
                     sha256=digest, parts=[name], language="objc",
                     objcAnchor="creation", token=variable)
        if not local:
            entry["ivar"] = True
        proposed.append((owner, (begin, end, site, entry, statement, name, macro)))

    def visit(cursor, parent=None, owner=None):
        kind = _kind(cursor)
        if kind in (c.CursorKind.OBJC_INSTANCE_METHOD_DECL, c.CursorKind.OBJC_CLASS_METHOD_DECL):
            owner = cursor.get_usr()
        if owner and kind == c.CursorKind.VAR_DECL:
            locals_seen[owner, cursor.spelling] += 1
        # 创建宏会展开为多条语句。若接在没有花括号的 if 后面，只有第一条受条件控制，
        # 绑定可能在对象尚未创建时执行，所以只接受花括号内直接列出的语句。
        if owner and parent == c.CursorKind.COMPOUND_STMT:
            inspect(cursor, owner)
        for child in cursor.get_children():
            if child.location.file and child.location.file.name == filename:
                visit(child, kind, owner)

    visit(tu.cursor)
    # 计数包含同一方法内的局部声明和通过检查的实例变量赋值。先遍历再决定取舍，
    # 否则先遇到的赋值会被当成唯一来源，漏掉后续分支中对同一变量的再次创建。
    accepted = []
    for owner, row in proposed:
        if locals_seen[owner, row[3]["token"]] == 1:
            accepted.append(row)
        else:
            skip("duplicateName")
    return accepted


def transform(path, raw, filename, arguments, *, skipped=None):
    """等长替换，声明和原右值仍在原作用域执行，仅附加一次绑定。"""
    mapped = bytearray(raw)
    entries = {}
    definitions = {}
    for begin, end, site, entry, statement, name, macro in declarations(path, raw, filename, arguments, skipped=skipped):
        if site in entries:
            raise Problem("OC 创建位置冲突")
        mapped[begin:end] = macro.ljust(end-begin-1) + b";"
        entries[site] = entry
        # 宏展开原始声明，并在同一个作用域追加函数调用；不能用 do/while 隐藏变量。
        var = entry["token"].encode()
        definitions[site] = (b"#define " + macro + b" " + statement +
            b" extern void LoopLabBindCreation(const void *, const char *, const char *) LOOPLAB_OBJC_CREATION_SYMBOL; " +
            b"LoopLabBindCreation(LOOPLAB_OBJC_VIEW_PTR(" + var + b'), "' + site.encode() + b'", "' +
            name.encode() + b'")\n')
    return bytes(mapped), entries, definitions
