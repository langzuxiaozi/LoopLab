# 第 2 章　源码语法分析

[课程目录](README.md) · [上一章](01-injection.md) · [下一章](03-vfs.md)

[Market 商品详情页](../../Market/Market/ProductController.m#L28-L39)连续创建了三个 `UILabel`。标题有 `detail.title`，价格和配送说明都没有 ID。搜索 `[UILabel new]` 能找到三处。怎样确定价格对应哪一处？如果把页面改写成 Swift，看到 `let price = UILabel()` 能断定这里创建了新对象吗？

先区分三个问题。**语法**描述这段代码长什么样。**语义**解释一个名字引用哪个声明，表达式具有哪种类型。**运行时**才知道某一次执行拿到了哪个对象。把三者分开，就能理解为什么有些看起来很简单的写法仍然会被跳过。

```mermaid
flowchart TD
    A["授权文件的源码快照"] --> B["SwiftParser 生成语法树"]
    A --> C["libclang 按指定参数生成 AST"]
    B --> D["SwiftUI 修饰链与显式 ID"]
    B --> E["Swift UIKit 变量与构造候选"]
    C --> F["OC 局部声明与实例变量赋值"]
    D --> G["返回原文位置和必要的上下文"]
    E --> G
    F --> G
    G --> H["生成替身后在运行时核对"]
```

图里两条 UIKit 创建路径都默认关闭。Swift 路径要求登记宿主源码并设置 `LOOPLAB_SWIFT_UIKIT_CREATION=1`。OC 路径要给 `LOOPLAB_OBJC_AST_ARGUMENTS` 指定本机 JSON 文件。已有 SwiftUI 标记和 OC 显式 ID 可以独立工作。

## 1. 从一次函数调用读懂语法树

看 [Voyage 的列表标题](../../Voyage/Voyage/JournalView.swift#L374-L380)。

```swift
Text("杭州漫游").font(.headline)
Spacer()
Text("\(places.count) 处风景").font(.subheadline)
```

假设要给第一行追加一个调试修饰符。只搜索 `Text(` 无法排除注释和字符串里的示例。寻找右括号也会受到第三行插值中括号的干扰。解析器按语言的语法规则组织节点，能够分别给出名字、参数、成员访问、调用和外层语句的范围。

把第一行的树简化成以下形状。沿着缩进读下去，最外层实际调用的是 `font`。

```text
CodeBlockItem
  FunctionCall                            整条表达式
    MemberAccess                          .font
      base → FunctionCall
               calledExpression → Text
               arguments → "杭州漫游"
    arguments → .headline
```

[SwiftSyntax 访问器](../../Tools/Sites.swift#L143-L164)从代码块中的独立调用开始，循环取出成员访问的 `base`。这是源码节选。

```swift
var root = expression
while let member = root.calledExpression.as(MemberAccessExprSyntax.self) {
    guard member.declName.baseName.text != "accessibilityIdentifier",
          let base = member.base?.as(FunctionCallExprSyntax.self) else { return .visitChildren }
    root = base
}
```

`root` 逐层回到 `Text`，`expression` 仍然指向最外层。前者给出定位用的词，后者给出追加修饰符的位置。接下来要核对[所属声明和容器](../../Tools/Sites.swift#L58-L141)。在要求具体 `Text` 类型的赋值或拼接中插入返回 `some View` 的修饰符，可能让合法代码无法通过类型检查。

遇到显式 ID 就停止合成。`.visitChildren` 仍允许[另一段访问逻辑](../../Tools/Sites.swift#L166-L182)处理原来的修饰符。[identifierParts](../../Tools/Sites.swift#L30-L45) 接受受限字面量或单个简单插值，记录静态部分。对于 `.accessibilityIdentifier(idFromServer)`，既不执行变量取值，也不把它当作无 ID 元素来覆盖。

## 2. SwiftParser 和 Python 之间传的是什么

[parse](../../Tools/instrument.py#L45-L75) 通过 `xcrun` 找到当前 Swift 工具链，从它的 `lib/swift/host` 加载 SwiftParser 和 SwiftSyntax。辅助程序缓存键包含解析程序源码、工具链路径和版本。业务 App 无需链接语法库。[批处理入口](../../Tools/instrument.py#L176-L215)按文件分批送入文本，避免每个文件都启动一次进程。

[逐文件解析缓存](../../Tools/swift_cache.py)把工具链和解析器指纹、UIKit 实验开关、文件原始字节一起纳入键。相同输入可以复用语法位置和跳过原因。只有本批未命中的输入才交给 SwiftParser，最后按原始顺序合并。路径尚未进入语法树，因此两份内容相同的文件能共用语法记录，随后仍各自生成自己的位置键。

[collect](../../Tools/Sites.swift#L350-L388) 用 `Parser.parse(source:)` 生成保留源码细节的语法树。有语法错误就跳过该文件。导入 SwiftUI 时运行第一组访问器，启用 UIKit 实验后再检查完整的 `import UIKit` 和辅助函数命名冲突。两组访问器可以处理同一个文件。

返回的 [Site](../../Tools/Sites.swift#L7-L28) 是一组坐标和声明信息。读写两端要对字段含义达成一致。

| 场景 | `[start, end)` 指向 | `argument` 指向 |
| --- | --- | --- |
| SwiftUI 无 ID | `Text` 等构造词 | 完整修饰链之后 |
| SwiftUI 显式 ID | `accessibilityIdentifier` | 第一个实参开头 |
| Swift UIKit 创建 | `price` 等变量名 | 初始化调用开头，另有 `creationEnd` 指向右括号之后 |

偏移从 0 开始，行和列从 1 开始。偏移和列按 UTF-8 字节计算。[transform](../../Tools/instrument.py#L108-L135) 在原始字节上再核对 `raw[start:end]` 和预期的名字。文件变了或坐标单位错了，都可能让这项检查失败。

例如对 `24a0dec` 版本的 [Voyage 主示例](../../Voyage/Voyage/JournalView.swift#L375-L379)实际运行解析器，杭州标题在第 376 行第 21 列，`[19384, 19388)` 正好是四个字节的 `Text`，插入点为 19420。顺着 `owner` 从里向外读，依次是 `HStack`、`VStack`、`NavigationStack`、`body`、`TravelGuide`。第 378 行的数量标题也走这条路径，说明单靠容器路径还无法区分两个相邻的同类控件。第 4 章使用[多页练习快照](../../Tests/Fixtures/Pages/JournalView.swift#L374-L378)，相同标题在第 375 行。两份文件的字节偏移不能混用。

## 3. 同名工厂的教训

读下面的教学示例。`price` 这个局部名字是新的，返回的对象却早已存在。

```swift
import UIKit

class Page {
    let cached = UIKit.UILabel()
    func UILabel() -> UIKit.UILabel { cached }

    func display() {
        let price = UILabel()
        print(price === cached)
    }
}
```

对 SwiftSyntax 来说，两个初始化表达式都是函数调用。只检查返回值是否为 `UIView` 会把工厂调用也认作创建位置。实现有三层保护。

1. [记录同名声明](../../Tools/Sites.swift#L199-L223)。收集本文件中 `func`、`let`、`typealias` 等关键字后面的名字。遇到未限定的 `UILabel()` 且表里有 `UILabel`，记为 `shadowedType`。这是全文件级的保守检查，同名声明即使在另一个类中也可能触发。
2. [检查变量所在上下文](../../Tools/Sites.swift#L252-L340)。只接纳白名单中的调用和独立绑定。沿父节点记录类型、方法、初始化器与变量名，同一路径的重名候选全部放弃。条件编译块、访问器、宏展开和普通闭包会被排除。[lazy 闭包例外](../../Tools/Sites.swift#L225-L241)要求立即调用，最后直接返回刚声明的 `let` 常量。
3. [生成的辅助函数](../../Tools/UIKitMarker.swift#L5-L11)同时收到调用结果和 `UILabel.self`。其他文件的同名函数可能躲过第一层。若名字解析成函数值，就无法通过元类型检查。

```swift
if constructor is UIKit.UIView.Type, let view = value as? UIKit.UIView {
    __llBindSwiftCreation(view, site, key)
}
return value
```

泛型函数返回原值，调用端只求值一次。[绑定函数](../../Overlay/ObjCAnchor.swift#L61-L85)还会保留已有创建记录，读取时优先尊重业务 ID。这些防护没有完成整个 Swift 模块的重载解析。额外引入的 `.self` 能否在真实工程中无歧义地编译，仍需宿主构建确认。

## 4. OC 为什么多要一份编译参数

[Market 网格](../../Market/Market/MarketGridController.m#L15-L24)里写着 `_priceLabel = [UILabel new];`。下划线只是命名惯例。若同名局部变量遮住了实例变量，两份源码的赋值语句可以完全相同。这里需要知道左值实际引用的声明。

libclang 把一份 `.m` 文件连同头文件、宏定义、语言模式等编译上下文解析成翻译单元。抽象语法树（AST）上的游标可用于访问节点类型、引用目标和源码范围。[解析入口](../../Tools/objc_creation.py#L73-L122)检查传入选项，按当前字节快照解析，同时记录宏展开。出现错误级诊断就停止。参数来自手工准备的文件级清单，SDK 搜索路径、宏、ARC 模式必须与目标构建相符。参数合法只能说明格式可接受，缺失某个 `-D` 也可能悄悄选中不同的条件分支。

[visit](../../Tools/objc_creation.py#L206-L229) 以方法的 USR（Clang 生成的声明标识）划分归属，只把本文件中复合语句的直接子项交给 [inspect](../../Tools/objc_creation.py#L130-L181)。局部声明要求只有一个 `VAR_DECL`。赋值则剥开 ARC 可能加入的单子节点包装，要求二元运算的左侧是成员引用。关键判断如下。

```python
if not var.referenced or var.referenced.kind != c.CursorKind.OBJC_IVAR_DECL:
    return
```

随后才检查单行文本形状、宏范围、变量名、构造类名和 [UIView 继承链](../../Tools/objc_creation.py#L52-L70)。允许的形式限于直接 `new` 或 `alloc/init`。网格中的 `initWithArrangedSubviews:` 不在范围内。方法内同名计数不唯一时也跳过。即使为 `price` 找到了创建语句，也不能推断最后一次修改 `price.textColor` 的位置。

## 动手实验　复现中文偏移和同名遮蔽

在仓库根目录运行。第一个实验只需 Python 3，观察同一段文本的两种坐标。

```sh
python3 -B - <<'PY'
line = "/* 中文 */ let price = UILabel()"
raw = line.encode()
i = line.index("price")
j = raw.index(b"price")
print(i, j, raw[i:i+5], raw[j:j+5])
assert j - i == 4 and raw[j:j+5] == b"price"
PY
```

两个汉字各占 3 字节，两个起点差 4。若读到的切片是 `b'let p'`，说明把 Python 字符索引用在了字节数组上。

第二个实验需要装有 SwiftParser 的 Swift 工具链。macOS 走 Xcode 的编译器查找方式，Linux 通过测试适配器从 PATH 定位同一工具链的 swiftc。它在临时目录编译仓库的解析工具，输入的两段 Swift 只参与语法分析。

```sh
PYTHONPATH=Tools python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
import instrument
from Tests import swift_command
from unittest.mock import patch

cases = [
    "import UIKit\nclass Page { let price = UILabel() }",
    "import UIKit\nclass Page { func UILabel() -> UIKit.UILabel { cached }; func display() { let price = UILabel() } }",
]
with TemporaryDirectory() as tmp, patch.object(instrument, "command", side_effect=swift_command.run):
    reasons = []
    rows = instrument.parse(Path(tmp).resolve(), cases, uikit=True, diagnostics=reasons)
    print([len(row) for row in rows], reasons)
PY
```

预期输出 `[1, 0] [{}, {'shadowedType': 1}]`。若看到 `missingSwiftParser`，检查 `xcrun --find swiftc`（Linux 用 `command -v swiftc`）选中了哪套工具链。第二段中的 `cached` 甚至没有声明，解析器仍能识别语法，这正好说明语法正确与类型检查成功的区别。

最后看一个 OC 反例。下面只单独调用[文本筛选规则](../../Tools/objc_creation.py#L15-L17)，不加载 libclang。把同一行前面的环境分别想象成“已有实例变量”和“方法内又声明了同名局部变量”。

```sh
PYTHONPATH=Tools python3 -B - <<'PY'
import objc_creation
for statement in [b"_priceLabel = [UILabel new];",
                  b"UILabel *price = [[UILabel alloc] init];",
                  b"UILabel *price = [self makeLabel];"]:
    match = objc_creation._SAFE.fullmatch(statement)
    print(match["name"] if match else None)
PY
```

预期依次得到 `b'_priceLabel'`、`b'price'` 和 `None`。第一行无论放在哪个环境里，正则看到的字节都相同。真正区分这两种环境要用前面的 `var.referenced`。装有匹配版本的 libclang 与 Python 绑定时，可继续读[宏与局部变量遮蔽的测试](../../Tests/test_objc_creation.py#L181-L199)。

**再换一个作用域。** 把同名工厂改为函数的闭包形参，在函数体中调用 `UILabel()`。原调用可以通过类型检查，但把该形参当元类型传入辅助函数，可能让非逃逸闭包发生逃逸。对照[编译前后比较](../build-index.md)，找出访问器在何处放弃插桩。试着说出“跳过一处”和“整个宿主无法编译”分别会影响谁。

**思考题**　把第二段调用写成 `UIKit.UILabel()`，同文件仍有 `func UILabel()`，会被同一条规则拦下吗？

**参考答案**　只要 `UIKit` 本身未被遮蔽，限定名会绕过针对裸名字的检查。可以改一处调用重跑，再对照[同名、闭包与混合文件回归测试](../../Tests/test_swift_creation.py#L174-L220)。下一章把这些坐标变成编译器真正读到的源码。

[下一章 · 虚拟源码替换](03-vfs.md)
