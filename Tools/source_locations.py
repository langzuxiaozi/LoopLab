"""把已脱敏的元素映射到当前授权的业务文件，查询过程不执行源码或设备输入。"""
from collections import defaultdict
import hashlib
import io
import json
import re

from common import valid_id
from ticket_protocol import ambiguous


# 从文件末尾的 locate 读起。把价格标签的声明下移一行，结构键可以不变，旧行号却失效了。
# verified_site 核对采集时的标记，_exact 再核对眼前的源码。复拍可以单独复用前一步，
# 分别查询新旧安装的索引，比较两次记录的声明身份。
def installation_index(root, installation):
    # 手机只提供安装 UUID。索引路径由 Mac 构造，索引内的文件名也只用于查内存字典。
    if not valid_id(installation):
        return {}
    path = root / "sources" / (installation + ".json")
    try:
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
            return {}
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RuntimeError):
        # 旧版未生成索引、缓存已删除或损坏均只丢失精确定位，仍可正常领取和查看标注。
        return {}


def is_creation(entry):
    return entry.get("objcAnchor") == "creation" or entry.get("swiftAnchor") == "creation"


def verified_site(index, site, identifier):
    """同一安装可以包含成百上千个 site。只有与本元素标识相符的那一个才能作为证据。
    旧安装没有显式版本，保留旧票据读取能力。未知版本、畸形模板都不能套用旧规则。
    """
    if not isinstance(site, str) or not re.fullmatch(r"[0-9a-f]{16}", site):
        return None
    if "version" not in index:
        entry = index.get(site)
        # 旧格式只记录显式标识，不能把缺少版本和结构键的缓存当成新构造词证据。
        return entry if isinstance(entry, dict) and "constructor" not in entry and "objcAnchor" not in entry and "swiftAnchor" not in entry else None
    entries = index.get("sites")
    if type(index["version"]) is not int or index["version"] != 2 or not isinstance(entries, dict):
        return None
    entry = entries.get(site)
    parts = entry.get("parts") if isinstance(entry, dict) else None
    if (not isinstance(identifier, str) or not isinstance(parts, list) or len(parts) not in (1, 2)
            or not all(isinstance(p, str) for p in parts) or not parts[0]):
        return None
    if "objcAnchor" in entry or "swiftAnchor" in entry:
        # 业务也可能碰巧使用 llswift. 开头的 ID。先看构建器写入的锚点类型，再核对键。
        # 创建记录的 token 指向变量名，例如 price。把它当 SwiftUI 的构造词会查错列。
        swift = "swiftAnchor" in entry
        prefix = "llswift" if swift else "llobjc"
        if (("objcAnchor" in entry and swift) or not is_creation(entry)
                or entry.get("language") != ("swift" if swift else "objc")
                or "constructor" in entry or "row" in entry
                or len(parts) != 1 or not re.fullmatch(prefix + r"\.[a-p]{20}", parts[0])
                or not isinstance(entry.get("token"), str)
                or not re.fullmatch(r"[A-Za-z_]\w*", entry["token"], re.ASCII)):
            return None
        return entry if identifier == parts[0] else None
    if entry.get("language") == "objc" and len(parts) == 2:
        # 模板标记必须有实际实例后缀，模板前缀自身不能作为商品身份。
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,96}",identifier[len(parts[0]):]):
            return None
    if "constructor" in entry:
        # 静态结构键完整匹配。动态行额外校验同一文件内的父声明和实例摘要格式。
        # 摘要用于同一标注跨轮比对，不能单凭摘要断言运行时画面或业务数据未变化。
        kind = entry["constructor"]
        if (kind not in ("Text", "Image", "Label", "Button") or len(parts) != 1
                or not re.fullmatch(rf"ll6\.{kind}\.[a-p]{{16}}", parts[0])):
            return None
        if "row" not in entry:
            return entry if identifier == parts[0] else None
        row = entry["row"]
        if not isinstance(row, str) or not re.fullmatch(r"[0-9a-f]{16}", row):
            return None
        # 例如 Text(place.name) 的 row 指向外层按钮的动态 ID 声明。父子关系由同一次
        # 语法遍历确定，两个文件即使碰巧写了相同的 ID 模板，也不能拼成一条记录。
        parent = entries.get(row)
        fields = parent.get("parts") if isinstance(parent, dict) else None
        if (not isinstance(fields, list) or len(fields) != 2 or "constructor" in parent
                or not all(isinstance(p, str) for p in fields) or len(fields[0]) < 3
                or parent.get("file") != entry.get("file") or parent.get("sha256") != entry.get("sha256")):
            return None
        base, _, instance = identifier.rpartition(".")
        return entry if base == parts[0] and re.fullmatch(r"[0-9a-f]{32}", instance) else None
    if len(parts) == 1:
        return entry if identifier == parts[0] else None
    # 允许动态值为空，但前后缀不能重叠。手机提交的值只参与字符串比较，不作为正则表达式。
    prefix, suffix = parts
    if (len(prefix) >= 3 and len(identifier) >= len(prefix) + len(suffix)
            and identifier.startswith(prefix) and identifier.endswith(suffix)):
        return entry
    return None


def _exact(root, tickets, files, sources):
    """按安装版本取对应的 site，逐文件核对当前摘要和 UTF-8 成员名位置。"""
    # 先按安装号合并索引读取，再按文件合并原文读取。两次分组都会打乱选区顺序，
    # 所以始终带着 (票据 ID, 元素下标)。同一列表模板的多个实例可能共用一个 site。
    installations = defaultdict(list)
    for ticket in tickets:
        for index, element in enumerate(ticket.get("elements", [])):
            if element.get("site"):
                installations[ticket["installID"]].append(((ticket["id"], index), element))
    requested = defaultdict(list)
    for installation, sites in installations.items():
        entries = installation_index(root, installation)
        for key, element in sites:
            entry = verified_site(entries, element["site"], element["identifier"])
            if entry is None:
                continue
            file, line, column = (entry.get(k) for k in ("file", "line", "column"))
            # 旧安装可能包含后来移出 Target 的文件。只在本轮清单里查相对路径，
            # 直接按索引里的文件名打开磁盘文件会让过期的登记继续生效。
            if (isinstance(file, str) and file in files and files[file].suffix == (".m" if entry.get("language") == "objc" else ".swift") and type(line) is int and line >= 1
                    and type(column) is int and column >= 1):
                requested[file].append((key, line, column, entry.get("sha256"), entry.get("constructor"),
                                        entry.get("token") if is_creation(entry) else None))

    result = {}
    for file, records in requested.items():
        # 一批可能重复圈中同一文件的不同位置。每个文件只编码和计算一次摘要，保留原换行符。
        raw = sources[files[file]].encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        lines = defaultdict(list)
        for key, line, column, expected, constructor, creation in records:
            # 一旦版本不同，旧行上仍能读到 Text 也可能只是相邻标题移了过来。
            # 此时让 locate 从当前源码重新找候选，避免把“看起来还对”的行号当作精确位置。
            if digest == expected:
                lines[line].append((key, column, constructor, creation))
        if not lines:
            continue
        for number, content in enumerate(io.BytesIO(raw), 1):
            for key, column, constructor, creation in lines.pop(number, []):
                # Swift 的列号从 1 开始且按 UTF-8 字节计数。不能把中文前缀按字符数换算。
                word = (creation or constructor or "accessibilityIdentifier").encode()
                # 摘要确认文件版本，边界确认这是整个词，避免旧列误落在 TextField 的 Text。
                position = column - 1
                if (content.startswith(word, position)
                        and not re.match(rb"[a-zA-Z0-9_]", content[position + len(word):position + len(word) + 1])):
                    result[key] = dict(file=file, line=number, column=column, kind="exact",
                                       match="creation" if creation else ("constructor" if constructor else "site"))
            if not lines:
                break
    return result


# 静态定位只识别常见 UI 调用的直接字符串实参和 UIKit 属性赋值。先依次跳过注释与其他
# 字符串，防止备注中的示例代码、普通常量或原始字符串被错误当成画面上的控件。
_TOKEN = re.compile(rb'//|/\*|(?<!#)(?P<raw>#+)?(?P<quote>"""|")|'
                    rb'\b(?P<name>accessibilityIdentifier|accessibilityLabel|Text|Button|Label|setTitle|text|title)'
                    rb'\s*(?P<op>\(|=(?!=))\s*"(?!"")')
_COMMENT = re.compile(rb'/\*|\*/')
_END = re.compile(rb'\\[^\r\n]|["\r\n]')
_TEMPLATE = re.compile(rb'([^\\"]{3,})\\\([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\)([^\\"]*)')


# 除直接字面量外，仅识别与 Objective-C 标记器相同的固定前缀拼接。
# 即使没有插入运行时标记，也能在原文中给出候选。普通常量与任意表达式不参与匹配。
_OBJC_TOKEN = re.compile(rb'//|/\*|(?P<raw>)(?P<quote>")|'
                         rb'(?<=\.)(?P<prefix_member>accessibilityIdentifier)\s*=\s*\[\s*'
                         rb'@"(?P<prefix>[A-Za-z][A-Za-z0-9_.-]{2,96})"\s+'
                         rb'stringByAppendingString:\s*[A-Za-z_]\w*\s*\]\s*;|'
                         rb'\b(?P<name>accessibilityIdentifier|accessibilityLabel|text|title|'
                         rb'setAccessibilityIdentifier|setAccessibilityLabel|setText|setTitle)'
                         rb'\s*(?P<op>=(?!=)|:)\s*@"')


def _tokens(data, objc=False):
    """返回成员名的字节偏移、成员名和直接字面量。无法可靠识别的表达式交给人工核对。"""
    cursor = 0
    while True:
        token = (_OBJC_TOKEN if objc else _TOKEN).search(data, cursor)
        if not token:
            return
        cursor = token.end()
        if objc and token["prefix"] is not None:
            yield token.start("prefix_member"), b"identifierPrefix", token["prefix"]
            continue
        if token.group() == b"//":
            end = data.find(b"\n", cursor)
            if end < 0:
                return
            cursor = end + 1
            continue
        if token.group() == b"/*":
            # Swift 支持多层块注释。迭代跳过，避免深嵌套造成递归溢出。
            depth = 1
            for marker in _COMMENT.finditer(data, cursor):
                depth += 1 if marker.group() == b"/*" else -1
                if not depth:
                    cursor = marker.end()
                    break
            else:
                return
            continue
        if token["raw"] or token["quote"] == b'"""':
            delimiter = token["quote"] + (token["raw"] or b"")
            end = data.find(delimiter, cursor)
            if end < 0:
                return
            cursor = end + len(delimiter)
            continue
        # 普通字符串只处理单行字面量，跳过转义引号。字符串拼接、转换等不冒充静态文字。
        for end in _END.finditer(data, cursor):
            if end.group().startswith(b"\\"):
                continue
            if token["name"] and end.group() == b'"' and end.start() - cursor <= 1024:
                # 看到开引号只能确定前缀。Text("价格" + unit) 里显示的值依赖 unit，
                # 必须再看闭引号后的分隔符，才能把直接实参与这类表达式区分开。
                tail = data[end.end():end.end()+128].lstrip(b" \t")
                member = token["name"]
                if objc and token["op"] == b":":
                    direct = member.startswith(b"set") and tail.startswith((b"]", b"forState:"))
                    member = member[3:4].lower() + member[4:]
                elif token["op"] == b"(":
                    direct = tail.lstrip().startswith((b")", b","))
                else:
                    # UIKit 属性限定为成员赋值，避免把 let title = "..." 等普通变量当成控件。
                    direct = (token.start() > 0 and data[token.start() - 1] == ord(".")
                              and (not tail or tail.startswith((b"\n", b"\r", b";", b"}", b"//"))))
                if direct:
                    yield token.start("name"), member, data[cursor:end.start()]
            cursor = end.end()
            break
        else:
            return


def _candidates(files, unresolved, sources):
    """每个文件只扫描一次。按匹配证据分组，重复命中保留少量样本并明确标记歧义。"""
    identifiers = {e["identifier"].encode() for _, e in unresolved if e["identifier"].strip()}
    labels = {e["label"].encode() for _, e in unresolved if e["label"].strip()}
    hits = defaultdict(list)
    if not identifiers and not labels:
        return hits
    for name in sorted(files):
        raw = sources[files[name]].encode()
        previous, line, last_break = 0, 1, -1
        for offset, member, value in _tokens(raw, files[name].suffix == ".m"):
            # 只编译固定模式。来自手机的字符、标点和路径始终只参与字节比较。
            keys = []
            if member == b"identifierPrefix":
                # 与运行时位置校验使用同样的实例后缀限制，空后缀或路径片段不能命中模板。
                keys = [("identifierTemplate", i) for i in identifiers
                        if i.startswith(value) and re.fullmatch(rb"[A-Za-z0-9_.-]{1,96}", i[len(value):])]
            elif member == b"accessibilityIdentifier":
                if value in identifiers and b"\\" not in value:
                    keys.append(("identifier", value))
                elif identifiers and b"\\(" in value:
                    template = _TEMPLATE.fullmatch(value)
                    if template:
                        start, end = template.groups()
                        keys = [("identifierTemplate", i) for i in identifiers
                                if i.startswith(start) and i.endswith(end) and len(i) > len(start) + len(end)]
            elif value in labels and b"\\" not in value:
                keys.append(("label", value))
            if not keys:
                continue
            # 在可能很长的单行上重复匹配时也只处理新增区间，避免每次从文件开头计算列号。
            breaks = raw.count(b"\n", previous, offset)
            if breaks:
                last_break = raw.rfind(b"\n", previous, offset)
                line += breaks
            previous = offset
            column = offset - last_break
            for key in keys:
                # 第二处命中已足以证明歧义。最多留三处给人对照，避免常见的“确定”
                # 在整个工程里出现很多次时撑大每张票据。列表长度不能当成总命中数。
                if len(hits[key]) < 3:
                    hits[key].append(dict(file=name, line=line, column=column))
    return hits


def locate(root, tickets, sources):
    """只从 agent.sources 的当前快照返回相对位置，不把标注自由文本解析成文件名或查询指令。"""
    # 只建立路径映射。精确命中直接按索引读取文件，静态回退逐文件处理，不物化全工程内容。
    files = {str(path): path for path in sources
             if not path.is_absolute() and ".." not in path.parts and path.suffix in (".swift", ".m")
             and str(path).isprintable()}
    locations = {t["id"]: [] for t in tickets}
    exact = _exact(root, tickets, files, sources)
    unresolved = []
    for ticket in tickets:
        for index, element in enumerate(ticket.get("elements", [])):
            key = ticket["id"], index
            if key in exact:
                location = dict(elementIndex=index, **exact[key])
                # 某个声明准确并不代表可确定其可见实例。统一沿用手机的歧义标记，
                # 仍返回已核实的模板位置供人工判断，避免工作台误报已经定位具体行。
                if ambiguous(element):
                    location["kind"] = "ambiguous"
                locations[key[0]].append(location)
            else:
                unresolved.append((key, element))
    hits = _candidates(files, unresolved, sources)
    for (uid, index), element in unresolved:
        # 同一元素优先稳定标识。多处复用同一标识时，不根据文件排序强选某一处。
        for match in ("identifier", "identifierTemplate", "label"):
            value = element["label" if match == "label" else "identifier"].encode()
            choices = hits.get((match, value))
            if choices:
                # 即使全工程只搜到一次，静态扫描也不知道该分支当时是否执行。
                # 一旦较强的线索有结果就停止，不能用唯一的文案替复用的业务 ID 做选择。
                kind = "candidate" if len(choices) == 1 and not ambiguous(element) else "ambiguous"
                locations[uid].extend(dict(elementIndex=index, kind=kind, match=match, **p) for p in choices)
                break
    return locations
