# 第 4 章　SwiftUI 精确定位

[课程目录](README.md) · [上一章](03-vfs.md) · [下一章](05-uikit.md)

在「行旅手记」里圈住「杭州漫游」，屏幕上明明只有四个字，为什么不能遍历一遍 `UILabel` 就找到写着这四个字的那行源码？再往下点「龙井村」，整张卡片都是按钮，怎样把这次点击归给地点名，而非步行说明或外层按钮？

本章沿着 Voyage 的[多页练习快照](../../Tests/Fixtures/Pages/JournalView.swift#L341-L379)追踪这两次选择。快照把「杭州漫游」固定在第 375 行，便于比对。运行中的主示例可能已经改过文案。读完后，你应该能分别回答**声明写在哪里、这一帧画在哪里、这一行展示哪条数据**。

```mermaid
flowchart TD
    A["SwiftSyntax 找到 Text 和修饰链"] --> B["虚拟源码追加背景标记"]
    A --> C["Mac 保存本次安装的 site 索引"]
    B --> D["SwiftUI 布局并更新透明视图"]
    D --> E["冻结窗口坐标和标记"]
    E --> F["识别动态行并按选区排序"]
    F --> G["票据带回 site 和控件标识"]
    G --> H["Mac 核对源码位置"]
    C --> H
```

## 1. 同一个标题在三处长什么样

先看[列表标题的原始代码](../../Tests/Fixtures/Pages/JournalView.swift#L374-L379)。

```swift
HStack {
    Text("杭州漫游").font(.headline)
    Spacer()
    Text("\(places.count) 处风景").font(.subheadline)
}
.foregroundStyle(Color.fog).padding(.horizontal, 24).padding(.vertical, 10)
```

1. **源码语法树**里有两个 `Text` 调用和一个 `Spacer`。SwiftSyntax 可以给出构造词所在的字节范围，这时还不知道屏幕宽度、字体大小和风景数量。
2. **SwiftUI 的视图声明**中，`HStack` 的内容闭包使用 `ViewBuilder`，它把多条视图表达式组合成一个内容值。`body` 重新求值时可以生成新的值。保存某次求值的 `Text` 也得不到它滚动之后的窗口矩形。
3. **运行时的 UIKit 视图层级**负责承载界面。SwiftUI 没有承诺每个 `Text` 对应一个独立的 `UILabel`。即使拿到同名无障碍节点，重复文案也会让反查出现多个候选。

LoopLab 在生成 Debug 编译输入时为标题追加一个透明背景。这个背景跟随标题参与布局，又有自己的 `UIView` 可以携带标记。第 3 章的 VFS 让业务源文件保持原样。

## 2. 从修饰链尾走回构造词，再到链尾插入

在 [Sites.swift 的语句访问器](../../Tools/Sites.swift#L143-L164)中，从外到内读 `Text("杭州漫游").font(.headline)`。最先看到的调用是 `font`。以下是向左查找的循环。

```swift
var root = expression
while let member = root.calledExpression.as(MemberAccessExprSyntax.self) {
    guard member.declName.baseName.text != "accessibilityIdentifier",
          let base = member.base?.as(FunctionCallExprSyntax.self) else { return .visitChildren }
    root = base
}
```

`expression` 一直指向完整调用，`root` 每次退回一级。抵达 `Text` 后，程序用它的首字节记录定位列，用 `expression` 的末尾记录插入点。这里有两个容易写错的地方。

- 如果把定位列记在 `font` 上，后来换成 `bold`，源码核验就很难说明这条记录对应什么控件。
- 如果在 `Text(...)` 后立即插入背景，后面的 `.padding()` 就在标记范围外。当前写法把同一条链上已有的修饰符都纳入测量。例子里的水平内边距属于外层 `HStack`，仍然不会算到标题上。

[上下文检查](../../Tools/Sites.swift#L89-L140)会沿父节点查找受支持的布局闭包和返回 `some View` 的成员。把背景加在要求具体 `Text` 类型的赋值或拼接中可能破坏类型检查，因此访问器只接收有限的独立调用。若链上已有 `accessibilityIdentifier`，循环会退出，让[另一条访问路径](../../Tools/Sites.swift#L166-L181)尝试读取显式标识。遇到无法解析的变量标识也不会偷偷补一个推断标识。

[Python 变换器](../../Tools/instrument.py#L136-L156)按 `owner` 路径和构造词分组。第 375 行的路径从内向外是 `HStack → VStack → NavigationStack → body → TravelGuide`。注意第 361 行「旅行指南」在另一个 `HStack` 中，走过的容器名称序列却相同。因此第 361、375、377 行同组，标题排第 2，共 3 个。这里的序号只说明代码结构，不能用作景点编号。

## 3. 动手把第 375 行变成编译器输入

在仓库根目录运行以下命令。这个练习只用 Python 和仓库代码，在内存里给出上面三行的语法记录，调用真实 `transform`。为看清插入位置，省略文件末尾的辅助类型。这里生成的片段用于观察，不能单独编译。

```sh
python3 -B - <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, "Tools")
import instrument

raw = Path("Tests/Fixtures/Pages/JournalView.swift").read_bytes()
owner = ["HStack", "VStack", "NavigationStack", "body", "TravelGuide"]
sites = []
offset = 0
for number, line in enumerate(raw.splitlines(keepends=True), 1):
    if number in (361, 375, 377):
        col = line.index(b"Text(")
        start = offset + col
        sites.append(dict(start=start, end=start+4, argument=offset+len(line.rstrip()),
                          line=number, column=col+1, parts=[], constructor="Text", owner=owner))
    offset += len(line)

def title(records):
    mapped, _ = instrument.transform(Path("JournalView.swift"), raw, records, b"")
    return mapped.splitlines()[374].decode().strip()

print(title(sites))
print(title(sites[1:]))
PY
```

第一次输出应与这版快照的实际解析结果相同。

```swift
Text("杭州漫游").font(.headline).__ll6View("fe58748906805d54375", "ll6.Text.odndajigeldfnkbp")
```

观察第二次输出。少传第 361 行记录后，标题排第 1，共 2 个，第二个字符串变为 `ll6.Text.hocmofehhpcaffdb`。原文件字节和标题起点没动，所以第一个字符串仍由同一个 16 位十六进制 `site` 和十进制行号 `375` 组成。

如果输出与示例不同，对照[两次计算的输入](../../Tools/instrument.py#L78-L113)逐项排查。

- 只有 `site` 不同，先看文件是否改过行尾。即便只把 LF 换成 CRLF，整个文件的摘要也会变。若报「语法位置已失效」，检查偏移是否按 UTF-8 字节计算，中文字符个数不能直接当字节数。
- 只有结构键不同，检查 `owner` 顺序、同组数量和序号。函数把摘要片段的十六进制数字映射成 `a` 到 `p`，避免一长串数字触发隐私遮罩。
- 两者都不同，先核对传入的相对路径。这两次都传 `JournalView.swift`，加上目录名会同时改变两个结果。

想检验自己填的语法记录是否合理，可在装有完整 Xcode 和 SwiftParser 的 Mac 上运行 `python3 Tests/verify_sites.py`。它会[调用真实解析器并改动内存中的文案](../../Tests/verify_sites.py#L80-L131)，应观察到「杭州漫游」从第 375 行移到第 376 行，结构键保持一致。这个实验检验声明和索引，窗口坐标还需在设备或模拟器上观察。

## 4. 透明背景如何得到矩形

[Marker.swift](../../Tools/Marker.swift#L31-L51) 中，`__ll6View` 调用 `self.background`，在 iOS 17 及以上嵌入一个 `UIViewRepresentable`。显式标识走 `__ll5ID`，它先把已经求值的标识交回业务修饰符，再用同一字符串生成背景。两种路径分别在图层名中写入 `LL6|` 与 `LL5|` 前缀。标题的标记可读成下面四段。

```text
LL6|fe58748906805d54|JournalView.swift:375|ll6.Text.odndajigeldfnkbp
```

从[桥接视图的三个方法](../../Tools/Marker.swift#L11-L28)可以看出分工。

- `makeUIView` 创建透明视图，关闭交互并隐藏无障碍子元素。外层也关闭命中测试，避免多出一个可点击或可朗读的标题。
- `sizeThatFits` 读取 SwiftUI 提议的宽高。两者都有限时按非负尺寸返回，任一缺失或非有限时返回 `nil`，交给默认测量。这个矩形表示布局范围，可能包含留白。
- `updateUIView` 每次更新都执行 `view.layer.name = tag`。若只在创建时写入，复用同一个背景视图显示另一行数据后，就可能带着上一行的标识。

[截图遍历](../../Overlay/Capture.swift#L280-L303)用 `view.convert(view.bounds, to: window)` 把局部矩形换到窗口坐标。直接读 `frame` 只能得到相对父视图的位置，嵌套滚动后尤其容易偏移。遍历遇到滚动或剪裁容器时收窄可见范围，[inspect](../../Overlay/Capture.swift#L228-L254) 再把候选与该范围求交。截图完成后，[与隐私遮罩相交的候选也会移除](../../Overlay/Capture.swift#L358-L372)。

## 5. 圈框擦到下一行，谁排在前面

[ranked](../../Overlay/Capture.swift#L143-L165) 先要求有交集，然后要求控件包含框心，或选框包含控件中心。通过后才计算分数。以下为源码节选。

```swift
let weight: CGFloat = element.inferred ? 1.4 :
    (element.site != nil ? 1.6 : (element.identifier.isEmpty ? 1 : 1.2))
let focus: CGFloat = containsCenter ? 1 : 0.35
return (intersection / max(1, union) * weight * focus, element)
```

用一组假设的窗口坐标手算。选框为 `(20, 96, 96, 34)`，四项依次为左上角的 x、y 和宽、高，单位是点。框心在 `(68, 113)`。交并比等于交集面积除以并集面积。

| 候选 | 矩形 | 推导 |
| --- | --- | --- |
| 推断出的标题 | `(24, 100, 80, 24)` | 整个标题在框内且包含框心，得分 `1920 / 3264 × 1.4 ≈ 0.824` |
| 带显式 site 的外层容器 | `(0, 80, 360, 110)` | 包住选框，但面积大，得分 `3264 / 39600 × 1.6 ≈ 0.132` |
| 下一行说明 | `(24, 128, 200, 20)` | 只擦到 2 点高，两种中心条件均不满足，直接剔除 |

排序保留前六名。[轻点选取](../../Overlay/Editor.swift#L315-L331)还有一步，它用 16 × 16 点的探测框取候选，优先保留能确认行身份的子控件。点在卡片留白处时，外层按钮仍可能入选。[保存票据](../../Overlay/Store.swift#L251-L270)时会根据最终选区重新取候选，用截图的逻辑宽高归一化坐标。不要把 PNG 像素宽度代入这里。

## 6. 龙井村和孤山共用一行源码

看[地点卡片](../../Tests/Fixtures/Pages/JournalView.swift#L407-L432)。第 420、421 行分别是 `Text(place.name)` 和 `Text(place.walk)`。每张卡片都执行这两行，单靠第 420 行的 site 只能找到名称模板。

**编译时先证明归属。** [rowReference](../../Tools/Sites.swift#L64-L87) 核对 `ForEach(places) { place in … }` 和第 431 行按钮标识里的 `place.id`。两个子控件有不同的结构键，但都指向同一父 site，标记还带上静态部分 `guide.place.` 的长度 12。这样无需给每个子控件重新执行一次 `place.id`。

**运行时再确认实例。** [resolveRows](../../Overlay/Capture.swift#L86-L141) 用父 site 找可见卡片，要求恰好一张包含子控件中心，且该行的完整标识唯一、长度大于 12。通过后，将完整父标识如 `guide.place.longjing` 的 SHA-256 摘要前 16 字节转为 32 个十六进制字符，追加到子控件的结构键。倒序排列时，龙井村的行号变了，业务 ID 仍是原来的值。

**证据不足时停止推断。** 如果两张卡片同时包住子控件中心，程序标记重复实例。[复拍匹配](../../Overlay/Capture.swift#L413-L430)会拒绝该目标。[Mac 核验](../../Tools/source_locations.py#L61-L82)会检查父子记录和实例后缀。若能核实声明但角色重复，结果降为 `ambiguous`。若缺少合法后缀，精确核验就会失败，[静态检索](../../Tools/source_locations.py#L279-L305)可能只给出候选，也可能没有结果。

**同一控件为什么能出现两次？** SwiftUI 的透明背景与系统暴露的无障碍节点都可能带着同一个业务 ID。[resolveRows](../../Overlay/Capture.swift) 先记住已标记控件的矩形。若无独立绑定的同名节点中心落在这个矩形内，就不把这次重复表示再计一遍。把节点移到另一张卡片，或者让它携带自己的绑定，结果就不同了。对照 [verifyRepeatedControls](../../Tests/ViewportChecks.swift)，试着解释为什么按 ID 简单去重会隐藏真正的重复实例。

## 课后自测

**给标题单独加 `.padding(12)`，圈选范围会怎样变？** 背景在该修饰符后插入，因此范围通常会随留白扩大。若加在外层 `HStack`，标题标记仍跟随自己的修饰链。

**把父标识改成 `"guide.place.\(other.id)"`，字符串长度没变，为什么还会失去行身份？** 插值没有引用当前循环参数 `place`，编译时就无法建立子控件与该行的归属。可对照[六种循环写法](../../Tests/verify_sites.py#L15-L50)，先猜哪一种能通过，再看断言。

[下一章 · UIKit 精确定位](05-uikit.md)
