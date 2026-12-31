# 第 5 章　UIKit 精确定位

[课程目录](README.md) · [上一章](04-swiftui.md) · [下一章](06-identity.md)

假设你在 Market 的商品详情页圈出橙色价格，写下「价格太抢眼，改成灰色」。一个定位器返回了创建 `UILabel` 的第 32 行。你准备修改这一行吗？

打开 [ProductController.m 第 28～39 行](../../Market/Market/ProductController.m#L28-L39)，先找出决定**对象、内容、颜色**的三行。

```objc
UILabel *price = [UILabel new];
price.text = TidePriceString([self.product[@"cents"] integerValue]);
price.textColor = UIColor.systemOrangeColor;
price.font = [UIFont preferredFontForTextStyle:UIFontTextStyleTitle1];
```

第 32 行创建对象，第 33 行填入内容，第 34 行才设置颜色。定位到 `price` 的创建处后，要沿着变量查找赋值，才能判断该改哪一行。如果需求变成「金额少了两位小数」，还要进入 `TidePriceString`。**创建锚点回答的是这个视图在哪里产生。** 它给读代码的人一个起点，不能自动追踪最后一次属性写入。

本章研究实验分支上默认关闭的两条创建定位路径。阅读和第一个实验无需设备。启用方法见 [Swift/UIKit 设置](../swift-uikit-creation.md) 和 [Objective-C 参数清单](../objc-creation-experiment.md)。两者均限定在已登记的宿主 App 源码范围。

## 先看对象的一生

在第 4 章，SwiftUI 的视图声明需要一个能观察几何位置的标记。UIKit 已经有可以遍历的真实视图对象。困难在于，走到截图那一刻，创建它的栈帧早已返回。我们要在对象刚刚创建时保存来源，并在它出现在屏幕上时取回这条记录。

```mermaid
flowchart TD
    S["Swift 包装构造调用"] --> V["实际创建的 UIView"]
    O["OC 原语句后追加绑定"] --> V
    V --> A["关联 site 和结构键"]
    A --> Q{"采集时有业务 ID 吗"}
    Q -->|有| B["读取当前 ID，核对显式绑定"]
    Q -->|无| C["取创建记录"]
    B --> R{"同键可见实例超过一个吗"}
    C --> R
    R -->|是| D["保留源码线索，标为重复实例"]
    R -->|否| E["保留业务 ID 或创建身份交给 Mac 核验"]
```

图中省略了遮罩、不可见视图和未成功绑定的情况。先记住两个量。`site` 是本次构建源码索引中的短键，结构键用来比较两次构建里的声明。下一章会实际生成它们。

## 1. 先跑一次没有创建锚点的对照实验

[同一页面的标题和按钮](../../Market/Market/ProductController.m#L28-L48) 都设置了 `accessibilityIdentifier`。我们只运行原有的 [Objective-C 显式 ID 变换](../../Tools/objc_sites.py#L89-L124)，看看单靠这条路径能找出什么。以下命令在仓库根目录执行，仅使用 Python 标准库和仓库代码。

```sh
PYTHONPATH=Tools python3 - <<'PY'
from pathlib import Path
import objc_sites

folder = Path("Market/Market")
for name in ("ProductController.m", "MarketGridController.m"):
    raw = (folder / name).read_bytes()
    mapped, sites = objc_sites.transform(Path(name), raw)
    assert len(raw) == len(mapped)
    for entry in sites.values():
        print(name, entry["line"], entry["parts"])
PY
```

在本教程对应的源码版本中，输出为

```text
ProductController.m 29 ['detail.title']
ProductController.m 47 ['detail.cart']
MarketGridController.m 42 ['catalog.name.', '']
```

最后一行来自 [商品单元格的配置方法](../../Market/Market/MarketGridController.m#L39-L47)。`parts` 中第一段是固定前缀，第二段是空后缀。实际的 SKU 要到运行时才知道，例如 `catalog.name.mist`。两份文件都没有输出价格，原因可以从 [`_STATEMENT` 的匹配范围](../../Tools/objc_sites.py#L7-L14)找到。它只接受特定形式的 ID 赋值，完全没有读取 `price.text`。

试着把问题反过来。若给价格写入工具生成的业务 ID，原来的 UI 自动化就可能观察到新标识。LoopLab 选择把创建信息放到关联对象里。先从 Swift 这条路径理解如何得到它。

## 2. Swift 如何让原来的对象继续流向业务代码

这是[测试夹具中的懒加载属性](../../Tests/test_swift_creation.py#L20-L37)。

```swift
lazy var subtitle: UILabel = {
    let label = UILabel()
    label.text = "lazy"
    return label
}()
```

如果把创建语句搬到闭包外，构造时机会改变。如果在绑定处又写一遍 `UILabel()`，就会得到第二个从未显示过的标签。分析器和改写器分别解决这两个问题。

1. [`lazyOwner`](../../Tools/Sites.swift#L225-L241) 从内部的 `let` 向外检查。它要求变量直接属于该闭包，末尾显式返回同名变量，闭包无显式签名且立即无参调用，外层是单个 `lazy` 属性。改成 `return other` 就失去了这条直接联系。普通事件回调不满足这些条件。
2. [访问变量声明](../../Tools/Sites.swift#L252-L342)时，分析器把外层的 `lazy:subtitle`、类型和内部变量名放进所属路径。两个不同属性都使用局部名 `label` 时，外层属性名能区分它们。结果同时记录**变量名的范围**与**构造调用的范围**。前者供编辑器定位，后者供编译时改写。
3. [`instrument.transform`](../../Tools/instrument.py#L108-L135) 在调用首尾各安排一次插入。原参数表达式保留在中间。下面是变换示意，短键已改成占位符。

```swift
let label = __llUIKitCreation(UILabel(), UILabel.self, "<site>", "<结构键>")
```

实际注入的[泛型函数](../../Tools/UIKitMarker.swift#L2-L11)很短。

```swift
private func __llUIKitCreation<T>(_ value: T, _ constructor: Any, _ site: String, _ key: String) -> T {
    // 跨文件同名方法也能返回 UIView。只有构造名本身解析为 UIView 元类型才绑定。
    if constructor is UIKit.UIView.Type, let view = value as? UIKit.UIView {
        __llBindSwiftCreation(view, site, key)
    }
    return value
}
```

`T` 保留调用返回的具体类型，后面仍能通过 `label.text` 操作标签。向下转换只在 `if` 内使用，返回的始终是传进来的值。对这个标签来说可以用 `===` 检查对象身份。绑定发生在原来的懒加载闭包内，首次读取属性时才执行。

### 一个很容易漏掉的反例

考虑下列简化代码，先猜每次调用 `make()` 会创建几个新标签。

```swift
final class Screen {
    let cached = UIKit.UILabel()
    func UILabel() -> UIKit.UILabel { cached }
    func make() -> UIKit.UILabel {
        let title = UILabel()
        return title
    }
}
```

答案是零。这里的 `UILabel()` 调用了同名方法，返回之前创建的对象。即使检查 `title is UIView`，结果也是真的。如果每次调用都写入来源，`cached` 就会从真正的创建行漂移到 `title` 的赋值行。

项目分三处限制这类误判。[同文件的名字遮蔽检查](../../Tools/Sites.swift#L199-L223)会保守跳过可疑的非限定调用。对于另一个文件中定义的方法，包装函数还要看传进来的 `UILabel.self` 能否通过 `UIView.Type` 检查，函数值无法通过。最后，运行时只允许第一次成功的创建绑定写入。前两步减少误绑，最后一步防止改写已有记录。它们没有实现完整的 Swift 类型解析，复杂重载仍需实际编译验证。

形参也会遮蔽类名。假设方法为 `func make(_ UILabel: () -> UIKit.UILabel)`，其中的 `UILabel()` 调用传入的闭包。若把 `UILabel.self` 传给接收 `Any` 的包装函数，非逃逸闭包就可能在编译阶段报错。访问器沿祖先节点检查函数、初始化方法和闭包的内部参数名。另一个方法仍可正常构造同名 UIKit 类型。

`@frozen` 结构体的存储属性初始值可能在模块外使用，访问器保留原声明并记录 `frozenStorage`，可对照[插桩前后的类型检查](../build-index.md)。另外，`@inlinable` 函数体可能要交给调用模块使用，不能直接依赖文件私有的辅助函数。只写 `import class UIKit.UILabel` 也不保证辅助函数能引用 `UIKit.UIView`。可在[上下文判断](../../Tools/Sites.swift#L243-L250)和[导入与重名检查](../../Tools/Sites.swift#L350-L375)看到这些跳过条件。

## 3. Objective-C 为什么要区分局部变量和实例变量

对照 [MarketTile 初始化方法](../../Market/Market/MarketGridController.m#L4-L27) 与详情页。

| 源码 | 需要证明的事实 | 处理 |
| --- | --- | --- |
| `UILabel *price = [UILabel new];` | 声明一个局部变量，构造类型一致 | 在声明后绑定 `price` |
| `_priceLabel = [UILabel new];` | 左值引用真实实例变量 | 在赋值后绑定 `_priceLabel` |
| `self.priceLabel = [UILabel new];` | setter 可能有自定义行为 | 跳过 |
| `UIStackView *stack = [[UIStackView alloc] initWithArrangedSubviews:...];` | 带参数的初始化超出本实验支持范围 | 跳过 |

只看下划线会把同名局部变量也算作实例变量。展开 [`inspect`](../../Tools/objc_creation.py#L130-L180) 可以看到检查顺序。局部声明必须只有一个 `VAR_DECL`。对赋值语句，代码先解开只有一个孩子的 `UNEXPOSED_EXPR`，这是 ARC 下可能出现的外层节点。再从二元表达式取左侧成员引用，最后看它引用了哪一类声明。

```python
if not var.referenced or var.referenced.kind != c.CursorKind.OBJC_IVAR_DECL:
    return
```

这句话只能确认左侧的身份。右侧仍要通过单行语句、宏展开范围、构造类型和 UIView 继承关系等检查。带花括号的代码块还有一层作用。创建宏会展开为原语句、函数声明和绑定调用。如果把多条语句直接塞到无花括号的 `if` 后面，就可能让绑定跑到条件之外。因此[遍历器只从复合语句的直接子项进入](../../Tools/objc_creation.py#L206-L229)。

再看[宏生成器](../../Tools/objc_creation.py#L232-L248)。它把原始声明留在原作用域，在后面追加一次 `LoopLabBindCreation`，传的是刚刚得到的变量。如果像普通多语句宏那样给新声明套上一层局部作用域，业务代码下一行就读不到 `price` 了。

### 选做实验　查看 Clang 将要展开的宏

这一段需要 [libclang 和匹配的 Python 绑定](../objc-creation-experiment.md#本地验证)。先读[测试里的最小类型声明](../../Tests/test_objc_creation.py#L27-L62)，它只定义了足够让 Clang 理解继承和消息发送的接口。`ARGS` 使用测试专用的 Objective-C 运行时参数，实际 iOS 工程需要自己的编译参数。

```sh
python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
sys.path[:0] = ["Tools", "Tests"]
from test_objc_creation import STUB, ARGS
import objc_creation

with TemporaryDirectory() as tmp:
    path = Path("Home.m")
    source = Path(tmp).resolve() / path
    source.write_bytes(STUB)
    mapped, sites, macros = objc_creation.transform(path, STUB, source, ARGS)
    assert source.read_bytes() == STUB and len(mapped) == len(STUB)
    print(sorted(entry["token"] for entry in sites.values()))
    site = next(k for k, v in sites.items() if v["token"] == "title")
    row = sites[site]["line"] - 1
    print(STUB.splitlines()[row].decode())
    print(mapped.splitlines()[row].decode())
    print(macros[site].decode().strip())
PY
```

先看第一行输出 `['detail', 'title']`。`unrelated` 的类型是 `NSObject`，`a` 和 `b` 在同一条声明里，`macro` 来自宏，两个名为 `same` 的变量分别在不同条件块内。它们各自触发了不同的跳过规则。再比较后面的三行。

- 原文里有完整的 `UILabel *title = [UILabel new];`。
- 虚拟文件的同一行只有 `LLC_` 开头的名字、补齐的空格和分号。把这一行改成 `print(mapped.splitlines()[row].count(b" "))`，可以数出所有空格，注意还要减去行首缩进。
- 对应的 `#define` 把原声明放在最前面，接着声明 C 函数，最后用同一个 `title` 调用它。宏体里的 `[UILabel new]` 只出现一次。

实验让 libclang 分析了原文，随后检查变换器的输出。要继续核对预处理后的结果，读[再次解析虚拟文件的测试](../../Tests/test_objc_creation.py#L227-L246)。它把头文件传给 `-imacros`，遍历新的 AST 统计真实的调用节点。

## 4. 两条语言路径如何在同一个 UIView 上会合

| 路径 | 宿主侧传什么 | 标注模块怎样接收 |
| --- | --- | --- |
| Objective-C | 对象指针及两个 C 字符串 | [`@_cdecl` 入口](../../Overlay/ObjCAnchor.swift#L43-L59)借用对象并读取字符串 |
| Swift | `AnyObject` 及两个 `String` | [`@_silgen_name` 入口](../../Overlay/ObjCAnchor.swift#L61-L75)按双方约定的 Swift 调用方式接收 |

OC 的 [ARC 与 MRC 转换](../../Tools/objc_sites.py#L44-L55)和 Swift 的 `takeUnretainedValue()` 配对使用。绑定函数在本次调用里借用视图，没有接管它的所有权。Swift 那条路径则要求两边的函数声明保持一致，单纯把符号名写成一样不能转换两套调用约定。

两个入口都先检查系统版本和主线程。阅读 Swift 入口末尾这几行。

```swift
guard objc_getAssociatedObject(view, &creationKey) == nil else { return }
objc_setAssociatedObject(view, &creationKey, LLBinding(site, key),
                         .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
```

- `&creationKey` 用静态变量的地址区分关联项。所有视图可以共用这把键，各自持有不同的值。
- `RETAIN` 让视图持有 [`LLBinding`](../../Overlay/ObjCAnchor.swift#L5-L13)。记录只存两个字符串，没有反过来持有视图。这样就不需要维护一张以对象地址为键、需要手动清理的全局表。
- 主线程上的检查和写入避免了多个线程争抢同一条创建记录。`MainActor.assumeIsolated` 不负责把后台任务切回主线程。运行条件不满足时，入口直接返回。

## 5. 截图时再决定用哪条线索

[采集逻辑](../../Overlay/Capture.swift#L305-L319)同时询问显式绑定和创建绑定。看起来 `creation?.identifier ?? view.accessibilityIdentifier` 把创建键放在了前面。真正的优先级藏在 [`loopLabCreation`](../../Overlay/ObjCAnchor.swift#L77-L85) 里。

```swift
guard view.accessibilityIdentifier?.isEmpty != false,
      let info = objc_getAssociatedObject(view, &creationKey) as? LLBinding else { return nil }
```

当业务 ID 非空时，`isEmpty` 返回 `false`，第一项检查就失败了。即使视图在初始化时绑定过创建信息，采集时也会用业务 ID。[显式绑定](../../Overlay/ObjCAnchor.swift#L32-L39)会比较保存时的 ID 和当前值，只有两者相同时才返回位置。若单元格复用后换了 ID，旧的显式位置不会冒充新商品的来源。

回到开头的价格。详情页只有一处价格时，可以提供创建位置，但跨安装仍需人工核对。列表有三张可见商品卡片时，三个价格对象可能来自同一行 `_priceLabel = [UILabel new];`。[采集器在选框排序前统计重复](../../Overlay/Capture.swift#L89-L141)，给这些记录保留来源并加上「UIKit · 重复实例」角色。即使只圈一张卡片，也无法只凭这行代码证明商品身份。[重新识别](../../Overlay/Capture.swift#L414-L430)会拒绝重复实例。

### 反例　两个价格都写了业务 ID

假设两个可见标签的 `accessibilityIdentifier` 都是 `product.price`。第一行显示 100 元，第二行显示 200 元。刷新后两行交换，原选区仍命中 `product.price`，但你看到的商品已经变了。即使拿掉第二行，原图也没有留下足够的信息来确认剩下的是哪一件商品。

[resolveRows](../../Overlay/Capture.swift) 在整页可见候选中统计身份，再按选框排序。有绑定时保留 `site` 用于查找声明，业务 ID 发生重复时记录 `identityKind=business` 和 `ambiguous=true`。未插桩的同名原生标签同样参与计数。原图或新图任一侧存在歧义就不能确认复拍。此时可以提问，修复需重新圈选唯一目标。若能改业务代码，试着让商品 ID 成为控件 ID 的一部分，避免使用排序后会变化的行号。

在 [verifyRepeatedControls](../../Tests/ViewportChecks.swift) 中分别跟踪有绑定和无绑定的两次循环。预测旧图有两项、新图只剩一项时返回什么，再读 `reidentified` 的第一个歧义检查。

## 实验与自测

从仓库根目录运行以下测试。第一条在没有 Swift 工具链时仍能检查索引和票据。第二条缺少 Python clang 绑定时会跳过，已安装绑定却找不到兼容的动态库时会报错。环境示例见 [OC 实验文档](../objc-creation-experiment.md)。

```sh
python3 -m unittest discover -s Tests -p test_swift_creation.py -v
python3 -m unittest discover -s Tests -p test_objc_creation.py -v
```

看输出中的测试名和 `skipped` 数量。读 [Swift 样例的断言](../../Tests/test_swift_creation.py#L263-L297)，逐个解释为什么多次访问懒加载属性拿到同一对象、同名工厂不绑定、已有键不能被覆盖、设置业务 ID 后读不到创建标记。这里的运行断言在 Linux 上用 UIKit 替身执行。再看 [OC 正反例](../../Tests/test_objc_creation.py#L227-L258)，比较 ARC 与 MRC 下的绑定调用数。两者都不能代替真机验收。

**思考题**　构建报告说一个文件有四个静态插桩点，手机上能读到几个创建锚点？

<details>
<summary>展开推理</summary>

仅凭报告无法确定。代码分支可能没有执行，懒加载属性也可能从未读取。有些对象后来得到了业务 ID，有些调用在运行时被识别为工厂。反过来，一条列表创建语句也能运行多次。先查 [报告的统计口径](../../Tools/instrument.py#L244-L267)，再依次看运行时绑定、视图可见性与遮罩、重复实例判断。

</details>

[下一章 · 跨版本源码定位](06-identity.md)
