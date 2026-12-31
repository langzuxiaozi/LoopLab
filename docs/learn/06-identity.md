# 第 6 章　跨版本源码定位

[课程目录](README.md) · [上一章](05-uikit.md) · [下一章](07-workflow.md)

第 5 章把价格标签追到了创建它的变量。现在你在文件开头加一行注释，重新构建，屏幕上的价格没有变。旧标注还指向第 3 行，新声明已经在第 4 行。直接把行号加一能解决这一次。如果同事同时删了另一个标签、复制了整个视图，或把文件移到另一个目录，该怎么判断？

本章做一次能复现的版本切换。先观察工具对同一个变量给出的三种答案，再读决定这些答案的代码。全程只需要 Python 3 和仓库源码。

## 1. 把一张标注拆开

展开 [`LLTicket` 与 `LLElement`](../../Shared/Wire.swift#L14-L64)。框住价格和标题时，手机会把两个元素放进同一张标注。两个元素共享截图和安装编号，各自有自己的 `identifier`、`role` 和可选的 `site`。在 Mac 上，同一张标注可以有多轮修改记录。

| 字段 | 它回答的问题 | 容易犯的错误 |
| --- | --- | --- |
| `ticket.id` 和轮次 `number` | 哪一条需求的哪一次处理？ | 把第一轮的截图当成第二轮的验收证明 |
| `installID` | 圈选或复拍时运行的是哪个安装包？ | 总是打开最近一次生成的索引 |
| `elementIndex` | 定位结果属于原数组里的第几个元素？从 0 开始 | 把第一个元素的复拍证明套给整个选框 |
| `site` | 在这次安装的索引中，到哪一条记录取行列？ | 把相同的短键当作同一次安装 |
| `identifier` | 当时观察到哪个业务 ID 或内部生成的键？ | 把创建声明的键当成商品 SKU |
| 索引中的 `sha256` | 手头的文件和编译前读取的文件逐字节一致吗？ | 拿加入辅助代码后的临时文件做比较 |

把安装号想成一次查询的起点。在 [`_build_flags` 保存索引的地方](../../Tools/instrument.py#L331-L342)，存在映射条目时，Mac 在 `sources/<安装 UUID>.json` 里保存版本 2 的位置字典或版本 3 的分片清单。对查询者而言，`sites` 都支持按短键查找记录。文件相对路径、精确行列和原文件摘要由 Mac 查索引确定。[SwiftUI 背景标记](../../Tools/Marker.swift#L39-L48)还会携带文件短名和行号供展示。即便屏幕上能看到 `JournalView.swift:375`，Mac 也要重新验证这条记录。

```mermaid
flowchart TD
    T["标注中的 installID"] --> I["读这一安装的 sources 索引"]
    E["元素的 site 和 identifier"] --> V{"索引格式、短键和身份匹配吗"}
    I --> V
    V -->|是| F{"文件在当前授权范围内且摘要相同吗"}
    F -->|是| W{"在给定行的字节列能读到预期词吗"}
    W -->|是| R{"采集时标了重复实例吗"}
    R -->|是| A["ambiguous，保留已核实的声明位置"]
    R -->|否| X["exact，返回行列和命中方式"]
    V -->|否| C["在允许的文件中查找静态线索"]
    F -->|否| C
    W -->|否| C
    C --> L["候选、歧义或无结果"]
```

## 2. 实验　给同一个 UILabel 建两份索引

从仓库根目录运行整段命令。为了把变量控制在「源码内容」和「实例角色」上，我们按 [SwiftSyntax 输出的字段](../../Tools/Sites.swift#L334-L340)手工提供一条解析记录。后面的变换、写索引和查询都调用仓库实现。两个安装编号在临时目录里生成，无需编译 App。

先预测两件事。注释会影响 `site` 和结构键中的哪一个？如果保留新文件和新索引，只把元素角色改成重复实例，返回的行号还在吗？

```sh
PYTHONPATH=Tools python3 - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
import common, instrument, source_locations

path = Path("Home.swift")
before = "import UIKit\nfinal class Home {\n    /* 中文 */ let price = UILabel()\n}\n"
after = "// 新版本\n" + before

def build(root, text):
    raw = text.encode("utf-8")
    start = raw.index(b"price")
    arg = raw.index(b"UILabel()")
    record = dict(start=start, end=start+5, argument=arg,
                  creationEnd=arg+len(b"UILabel()"), parts=[],
                  owner=["class:Home", "price"], creationType="UILabel", callee="UILabel",
                  line=raw.count(b"\n", 0, start)+1,
                  column=start-raw.rfind(b"\n", 0, start))
    _, sites = instrument.transform(path, raw, [record], b"")
    install = common.identifier()
    common.save(root / "sources" / (install + ".json"), dict(version=2, sites=sites))
    site, entry = next(iter(sites.items()))
    return install, site, entry["parts"][0]

def query(root, version, text, role="UIKit · 创建 · UILabel"):
    install, site, key = version
    element = dict(identifier=key, site=site, role=role, label="")
    ticket = dict(id="t", installID=install, elements=[element])
    hits = source_locations.locate(root, [ticket], {path: text})["t"]
    return [(x["kind"], x["line"], x["column"]) for x in hits]

with TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    a, b = build(root, before), build(root, after)
    print("site 改变", a[1] != b[1], "结构键相同", a[2] == b[2])
    print("旧索引查旧文件", query(root, a, before))
    print("旧索引查新文件", query(root, a, after))
    print("新索引查新文件", query(root, b, after))
    print("同一声明的多个实例", query(root, b, after, "UIKit · 重复实例"))
PY
```

预期输出如下。

```text
site 改变 True 结构键相同 True
旧索引查旧文件 [('exact', 3, 22)]
旧索引查新文件 []
新索引查新文件 [('exact', 4, 22)]
同一声明的多个实例 [('ambiguous', 4, 22)]
```

`query` 只构造定位器所读的字段，真实票据还要经过 [`valid_ticket`](../../Tools/workflow.py#L99-L138) 校验。这里的 `label` 刻意留空，源码里也没有可匹配的业务 ID。旧索引失效后，静态查询找不到其他证据，才会看到空列表。最后一行保留了第 4 行，因为「创建语句在哪里」依然可以核实。

这里故意沿用旧票据的中文 `role`。新票据由 [LLElement](../../Shared/Wire.swift) 同时写入 `framework`、`identityKind`、`ambiguous`，Mac 在 [valid_identity](../../Tools/ticket_protocol.py) 检查字段是否齐全、含义是否相容。只有旧记录才从角色文字推断创建来源。可以把最后一次查询的元素换成 `dict(identifier=key, label="", site=site, role="Price", framework="uikit", identityKind="creation", ambiguous=True)`，其中 `key` 和 `site` 取自本次索引。即使展示文字换成英文，声明仍能找到，实例仍有歧义。

### 第 22 列是怎么算出来的

把第三行分成四段，光标放在 `price` 的 `p` 前面。缩进占 4 字节，`/* ` 占 3 字节，两个汉字在 UTF-8 下共占 6 字节，` */ let ` 占 8 字节。前面共 21 字节，首列按 1 计数，所以得到 22。若在这一行用 Python 的 `str.index` 找位置并加一，会得到 18。两种结果差的 4 正好是两个汉字各多出的 2 字节。

代码中的 `rfind` 返回上一个换行字节的下标。两次下标相减已经把列换成了从 1 起算。若在第一行找不到换行，`rfind` 返回 -1，同样成立。读回时使用 `column - 1`，再用原始字节切片。编辑器里 Tab 的视觉宽度也不参与计算。

## 3. 为什么要同时算摘要、短键和结构键

看 [`transform` 的前半段](../../Tools/instrument.py#L92-L135)。计算的先后顺序很重要。

```python
digest = hashlib.sha256(raw).hexdigest()
stamps = {r["start"]: hashlib.sha256(f"{path}:{digest}:{r['start']}".encode()).hexdigest()[:16]
          for r in sites}
```

1. `raw` 仍然是原文件的字节。把摘要保存在每条索引记录里，可以对照编辑器当前拿到的文件。即使只改了文件末尾的一条注释，开头声明的旧记录也会失效。这样做会放弃一些仍然可用的位置，换来明确的文件版本边界。
2. `stamps` 把相对路径、文件摘要、词的起始字节偏移拼在一起。相同文件内两个同名词也有不同偏移。取前 16 个十六进制字符方便在视图和票据之间传递。这个短键没有包含安装 UUID，所以原封不动地构建两次可以拿到相同的 `site`。查询时仍然要先选安装。
3. 创建键另外计算。实验中的 `material` 来自 `["Home.swift", ["class:Home", "price"], "UILabel"]`。注释、偏移和展示文本都没有进入这组输入。重命名 `price` 或把类型改成 `UIButton`，对应的输入就变了。

[SwiftUI 的 `_view_key`](../../Tools/instrument.py#L78-L89) 用同样的思路解决另一类问题。几个相邻的 `Text` 可能完全没有变量名，先按所属结构和构造词分组，再用组内序号与总数区分。假设原来有两个同组的 `Text`，第一个的位置是 `(1, 2)`。在它前面插入一个同组的 `Text` 后，原声明变成 `(2, 3)`，新声明是 `(1, 3)`。两者都不会直接拿走原来的 `(1, 2)`。如果只是交换两个同组声明，总数没有变化，序号仍可能指向另一段内容。仅凭结构无法证明业务数据相同。

| 路径 | 参与结构键的材料 | 不能靠它确定的事 |
| --- | --- | --- |
| [SwiftUI](../../Tools/instrument.py#L136-L155) | 文件路径、所属结构、构造词、组内序号和数量 | 同一个列表模板这次展示哪条数据。动态行还需父行身份 |
| [Swift/UIKit](../../Tools/instrument.py#L114-L134) | 文件路径、所属声明路径含变量名、构造类型 | 同一段代码创建的第几个对象 |
| [Objective-C](../../Tools/objc_creation.py#L182-L204) | 文件路径、方法的 Clang 符号引用标识 USR、变量身份，实例变量加 `ivar:` 前缀 | 同一方法的哪一次执行，或单元格复用到了哪个商品 |

代码里的 `translate` 把十六进制字符 `0…f` 一一映射成 `a…p`，减少连续数字被隐私遮罩识别成号码的机会。短键和结构键都只是查找与比较用的值。它们不能授予读文件的权限，也不能证明画面内容相同。

## 4. 逐关阅读一次查询

**索引从哪里来。** [`installation_index`](../../Tools/source_locations.py#L14-L16) 调用[索引读取器](../../Tools/site_index.py#L115-L130)，要求安装号是合法 UUID，由本机构造路径，检查解析后的路径、普通文件和 16 MiB 上限。清单缺失或 JSON 损坏会得到空字典。大工程还会按需载入单片不超过 2 MiB 的记录，检查分片摘要、条数和键前缀。动态行的父子记录即使位于不同片也能核对。可用[分片读取实验](../build-index.md)验证。原截图和需求仍能查看。

**短键和元素能否配对。** [`verified_site`](../../Tools/source_locations.py#L23-L90) 首先限定 `site` 为 16 个小写十六进制字符。版本 2 和版本 3 的创建记录都要匹配语言、锚点类型、变量词和完整的 `parts[0]`。把同一次构建里另一个标签的合法 `site` 填进来，结构键不同就会失败。SwiftUI 动态行还会核对父记录、文件、摘要和实例后缀的格式。兼容旧的无版本索引时，不允许把新式创建记录当作旧式显式标识读取。

**当前源码还能否使用行列。** [`locate`](../../Tools/source_locations.py#L272-L292) 从调用方传入的源码快照筛选相对路径。[`_exact`](../../Tools/source_locations.py#L93-L142) 先按安装收集元素，再按文件合并请求。索引里写的路径必须已经在允许的文件字典里。每个涉及的文件只编码、计算一次摘要，再按行取对应记录。最后检查的词由下式选择。

```python
word = (creation or constructor or "accessibilityIdentifier").encode()
```

这里的 `creation` 是索引中的变量词，例如 `price`。SwiftUI 声明用 `Text` 等构造词，显式标识用 `accessibilityIdentifier`。实现还检查词尾是否紧跟 ASCII 字母、数字或下划线，避免只读到 `TextField` 的前四个字节就认成 `Text`。这是对索引位置的快速复核，完整语法分析已经在构建阶段做过。

**没有精确命中时怎么办。** [静态扫描](../../Tools/source_locations.py#L145-L224)会跳过注释和无关字符串，识别部分直接写在 UI 调用或属性赋值上的字面量。[候选收集与选择](../../Tools/source_locations.py#L227-L305)依次尝试固定标识、标识模板、显示文本，取第一个有结果的类别，每个键最多留下三处样本。只有一处且实例无歧义时标 `candidate`。多处命中或采集时就无法区分实例，都标 `ambiguous`。不能从展示了三处推断工程里刚好只有三处。

读结果时同时看 `kind` 和 `match`。例如 `ambiguous + creation` 表示创建处已核实，实例仍有歧义。`ambiguous + label` 表示文案线索仍不足以锁定目标。先检查票据的 `ambiguous`，再比较各候选所在页面。

## 5. 第二轮如何找到新行，又保留第一轮证据

假设第一次圈选了价格和标题，价格排在第 0 位。改完价格后文件内容变了。新安装拍到价格时，程序需要决定哪些位置可以更新。

1. [`confirm_frame`](../../Tools/workflow.py#L24-L96) 检查标注、轮次、安装、页面和主元素等信息。UIKit 创建定位要求手动确认，创建角色还要在原安装和新安装中都找到匹配的创建记录。重复实例即使加上 `manual` 也不能通过。这里校验的是复拍证明。
2. 下一次领取或查看时，[`_last_match`](../../Tools/sends.py#L141-L157) 检查证明是否仍属于最近一轮 `fixed` 结果，页面、安装和标识是否相符。拿不到合格证明时仍从原票据查起。
3. [`source_locations`](../../Tools/sends.py#L160-L190) 临时复制首元素，改用新安装号和新 `site`。标题没有相同的复拍证明，所以仍查旧安装。合并时把后半段结果的 `elementIndex` 加一，恢复原来的数组位置。原票据和第一张截图都保留。
4. 两组查询都重新执行 `_exact`。若新安装后又编辑了同一文件，刚才验证过的复拍也不能让过期行号继续生效。

因此，同一个选框里出现「价格有新行号，标题只有候选」完全合理。可以在[第二轮定位测试](../../Tests/test_locations.py#L112-L206)里对照这两个元素的断言，再看[创建锚点的手动复拍反例](../../Tests/test_swift_creation.py#L77-L142)。

## 动手验证

```sh
python3 -m unittest discover -s Tests -p test_locations.py -v
```

把上面实验的 `after` 改成 `before + "// 尾注\n"`。再把 `after` 改成 `before`。两次都先写下对安装号、`site`、结构键和行列的预测。可用 `print(a[0] == b[0])` 观察安装编号。

<details>
<summary>展开核对</summary>

尾注不改变变量的行列，仍是第 3 行第 22 列。整个文件的摘要变了，`site` 随之改变，结构键保持相同，旧索引失效。两次使用完全相同的源码时，两个新生成的安装编号不同，`site` 与结构键都相同，旧索引查询相同内容仍能命中。若改用 `query(root, (b[0], b[1], "llswift." + "a"*20), after)` 传入错误的结构键，即便行列与摘要完全正确，这条记录也通不过身份核对。

</details>

[下一章 · AI 自动修改闭环](07-workflow.md)
