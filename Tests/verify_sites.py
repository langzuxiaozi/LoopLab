"""使用本机 SwiftParser 和授权样本验证行列、模板与版本切换，无需真机或 Codex。"""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Tools"))
import common
import instrument
import swift_command
from source_locations import locate


def verify_rows(work, original):
    """真实 ForEach 和显式键路径只复用已有业务标识，缺少稳定锚点的循环不能产生实例键。"""
    sample = r'''
import SwiftUI
struct Rows: View {
    var body: some View {
        ForEach(items, id: \.code) { row in
            HStack { Text(row.title) }.accessibilityIdentifier("line.\(row.code).title")
        }
        ForEach(items, id: \.code) { row in
            HStack { Text(row.title) }.accessibilityIdentifier("line.\(row.id)")
        }
        ForEach(items.indices, id: \.self) { i in
            HStack { Text(items[i].title) }.accessibilityIdentifier("line.\(i)")
        }
        ForEach(items) { row in HStack { Text(row.title) } }
        ForEach(items) { row in
            HStack { Text(row.title) }.accessibilityIdentifier("line.\(other.id)")
        }
        ForEach(items) { row in
            HStack {
                ForEach(row.parts) { part in
                    HStack { Text(part.title) }.accessibilityIdentifier("part.\(part.id)")
                }
            }.accessibilityIdentifier("line.\(row.id)")
        }
    }
}
'''
    moved = "// 换一行并修改步行时长的样式\n" + original.replace("Text(place.walk)", "Text(place.walk).bold()")
    test, before, after = instrument.parse(work, [sample, original, moved])
    encoded, entries = instrument.transform(Path("Rows.swift"), sample.encode(), test, b"")
    inferred = [entry for entry in entries.values() if "constructor" in entry]
    if (len(inferred) != 1 or entries[inferred[0].get("row")]["parts"] != ["line.", ".title"]
            or encoded.count(b"row.code") != 1 or encoded.count(b".__ll6View(") != 1):
        raise RuntimeError("不能重复求值身份属性、推断未匹配的键路径或把嵌套循环当作单层业务行")

    def inspect(source, records):
        raw = source.encode()
        mapped, sites = instrument.transform(Path("JournalView.swift"), raw, records, b"")
        if mapped.count(b"place.id") != raw.count(b"place.id"):
            raise RuntimeError("临时构建新增或移除了业务标识属性读取")
        result = {}
        for field in ("name", "walk"):
            offset = raw.index(("Text(place." + field + ")").encode())
            line = raw.count(b"\n", 0, offset) + 1
            site, row = next((k, r) for k, r in sites.items() if r["line"] == line)
            anchor = row.get("row")
            key, = row["parts"]
            if (not anchor or sites[anchor]["parts"] != ["guide.place.", ""]
                    or f'"{key}:{anchor}:12"'.encode() not in mapped):
                raise RuntimeError("指南行内控件没有绑定到同一文件正确的父行标识")
            result[field] = key, site, anchor
        if result["name"][0] == result["walk"][0] or result["name"][2] != result["walk"][2]:
            raise RuntimeError("同一行的标题和副标题必须有不同结构键、相同父声明")
        return result

    old, new = inspect(original, before), inspect(moved, after)
    for field, (key, site, parent) in old.items():
        current, new_site, new_parent = new[field]
        if key != current or site == new_site or parent == new_parent:
            raise RuntimeError("修改样式后应保留子控件的结构键，切换到本次构建的父子声明")
    print("动态行语法验证通过，指南卡片标题与副标题保留不同结构键，业务 ID 没有额外求值。")


def verify_views(work, original):
    """在隔离目录测试真实语法树。先验证无 ID 的整份文件，再验证与已有标识共存的应用。"""
    sample = r'''
import SwiftUI
struct Plain: View {
    var body: some View {
        VStack {
            Text("标题").font(.title).bold()
            Label("地点", systemImage: "map")
            Image(systemName: "map").resizable()
            Button {} label: { Text("子标题") }
            ForEach(names, id: \.self) { name in Text(name) }
            Text("要求 Text 类型") + Text("拼接")
        }
    }
}
'''
    renamed = "// 校验行号变化 📍\r\n" + original.replace("杭州漫游", "杭州漫步").replace("散步笔记", "漫游笔记")
    views, old, new = instrument.parse(work, [sample, original, renamed])
    if [r["constructor"] for r in views] != ["Text", "Label", "Image", "Button"]:
        raise RuntimeError("无标识控件识别有误，或误处理了 Button 子标签、重复模板、Text 拼接")
    output, _ = instrument.transform(Path("Plain.swift"), sample.encode(), views, b"")
    if output.count(b".__ll6View(") != 4 or b".bold().__ll6View(" not in output or b"__ll5ID" in output:
        raise RuntimeError("临时标记必须位于完整修饰链末尾，不能新增业务标识")

    def inspect(text, records, title):
        # 不能按源文件行号硬编码查找。每个展示标题对应且仅对应一个实际 Text 声明。
        fragment = ('Text("' + title + '")').encode()
        raw, path = text.encode(), Path("JournalView.swift")
        start = raw.index(fragment)
        _, index = instrument.transform(path, raw, records, b"")
        line = raw.count(b"\n", 0, start) + 1
        site, entry = next((key, row) for key, row in index.items() if row["line"] == line)
        if entry.get("constructor") != "Text" or not entry["parts"][0].startswith("ll6.Text."):
            raise RuntimeError("原本没有标识的标题未生成结构键")
        build = common.identifier()
        common.save(work / "sources" / (build + ".json"), dict(version=2, sites=index))
        element = dict(identifier=entry["parts"][0], label="", site=site)
        request = dict(id="title", installID=build, elements=[element])
        hits = locate(work, [request], {path: text})["title"]
        column = start - raw.rfind(b"\n", 0, start)
        if hits != [dict(elementIndex=0, kind="exact", match="constructor",
                         file=str(path), line=line, column=column)]:
            raise RuntimeError("控件的源码位置未能通过安装索引和中文 UTF-8 行列校验")
        return entry["parts"][0], site, line

    for before, after in (("杭州漫游", "杭州漫步"), ("散步笔记", "漫游笔记")):
        key, site, line = inspect(original, old, before)
        current, next_site, next_line = inspect(renamed, new, after)
        if key != current or site == next_site or next_line != line + 1:
            raise RuntimeError("标题修改后应保留结构键，并换用新安装的源码位置")
        print(f"{before} 无业务标识，重新编译后从第 {line} 行定位到第 {next_line} 行，结构键一致。")


def verify():
    # 读取固定的指南样本。第二次只在内存中加入一行注释，验证显示行号会跟随版本变化。
    path = Path("JournalView.swift")
    original = (ROOT / "Tests/Fixtures/Guide/JournalView.swift").read_text()
    shifted = "// 旅行指南 📍\r\n" + original
    controls = r'''
import SwiftUI
struct Example: View {
    var body: some View {
        Text("甲").accessibilityIdentifier("title")
        Text("乙").accessibilityIdentifier("guide.\(item.id).title")
        Text("丙").accessibilityIdentifier("guide.\(item.id).\(part)")
        Text("丁").accessibilityIdentifier("guide.\(load())")
        Text("戊").accessibilityIdentifier(variable)
        // Text("己").accessibilityIdentifier("comment")
    }
}
'''
    with tempfile.TemporaryDirectory(prefix="LoopLab Sites ") as tmp:
        work = Path(tmp).resolve()
        parsed = instrument.parse(work, [original, shifted, controls])
        # 若当前工具链没有 SwiftParser，此处应明确报错，不能将空索引当成通过。
        if [entry["parts"] for entry in parsed[2]] != [["title"], ["guide.", ".title"]]:
            raise RuntimeError("未能识别受支持的标识符，或误处理了变量、注释和复杂插值")

        def query(text, build, site):
            # 只调用纯定位函数。这里的输入从不写入手机、队列、发送记录或验收记录。
            element = dict(identifier="guide.nearby.longjing", label="", site=site)
            request = dict(id="location-check", installID=build, elements=[element])
            return locate(work, [request], {path: text})[request["id"]]

        def precise(text, sites):
            _, entries = instrument.transform(path, text.encode(), sites, b"")
            build = common.identifier()
            common.save(work / "sources" / (build + ".json"), dict(version=2, sites=entries))
            keys = {tuple(entry["parts"]): key for key, entry in entries.items()}
            key = keys[("guide.nearby.", "")]
            hit, = query(text, build, key)
            # 同文件中的另一个有效 site 也不能证明这次命中。错误编号只允许返回检索结果。
            wrong = keys[("guide.return.", "")]
            if hit["kind"] != "exact" or any(r["kind"] == "exact" for r in query(text, build, wrong)):
                raise RuntimeError("控件与映射位置不一致")
            return build, key, hit["line"]

        build, key, line = precise(original, parsed[0])
        _, _, next_line = precise(shifted, parsed[1])
        if next_line != line + 1 or any(r["kind"] == "exact" for r in query(shifted, build, key)):
            raise RuntimeError("源码已移动却仍命中旧位置")
        print(f"SwiftParser 实测通过，guide.nearby.longjing 从第 {line} 行移至第 {next_line} 行，"
              "错误控件和过期版本均未返回精确定位。")
        # 各组回归使用当时的演练起点，避免后续修改文案、增加修饰符时误测另一版页面。
        verify_views(work, (ROOT / "Tests/Fixtures/Pages/JournalView.swift").read_text())
        verify_rows(work, (ROOT / "Tests/Fixtures/Devices/JournalView.swift").read_text())


if __name__ == "__main__":
    with patch.object(instrument, "command", side_effect=swift_command.run):
        verify()
