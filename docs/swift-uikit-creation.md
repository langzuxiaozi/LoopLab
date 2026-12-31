# Swift/UIKit 无业务 ID 创建定位（实验）

[八章源码教程](learn/README.md) · [第 5 章　UIKit 创建定位原理](learn/05-uikit.md) · [第 6 章　索引与复拍证明](learn/06-identity.md)

在已登记编译范围的宿主 App 中，LoopLab 可以将圈选的 UIKit 控件关联到 Swift 变量声明。此功能默认关闭，独立于 [Objective-C 创建定位](objc-creation-experiment.md)，单独开启时无需 Python clang 包。

## 在 Mac 上启用

从仓库根目录执行以下命令。将工程、Scheme、Target 和源码根目录替换为本机工程的值。未签名构建仅验证编译与链接。

```sh
export LOOPLAB_SWIFT_UIKIT_CREATION=1
Tools/loop check-device-build --project "$PWD/Market/Market.xcworkspace" \
    --scheme Market --target Market --source-root Market --inspect-target
```

真机验证时，从同一终端启动构建流程，确保实际运行 Tools/loop 的进程继承环境变量。取消开关后重新构建可关闭实验。

```sh
unset LOOPLAB_SWIFT_UIKIT_CREATION
```

## 可识别的声明

在直接导入 UIKit 的 Swift 文件中，支持单个存储属性或局部变量的直接构造，包括多行参数和 UIKit 模块前缀。例如在独立测试工程中使用下面的页面。

```swift
import UIKit

final class Home: UIViewController {
    private lazy var titleLabel: UILabel = {
        let label = UILabel()
        label.text = "商品名称"
        return label
    }()
    override func viewDidLoad() {
        super.viewDidLoad()
        titleLabel.frame = CGRect(x: 24, y: 120, width: 280, height: 44)
        view.addSubview(titleLabel)

        let action = UIButton(type: .system)
        action.frame = CGRect(x: 24, y: 180, width: 120, height: 44)
        action.setTitle("查看详情", for: .normal)
        view.addSubview(action)
    }
}
```

- 支持 UIView、UILabel、UIButton、UIImageView、UIStackView 等 15 个常用类型，完整列表见 [UIKitSites.views](../Tools/Sites.swift#L190-L194)。SwiftSyntax 排除同文件的同名工厂及类型遮蔽。运行时检查构造名是否为 UIView 元类型、实例是否为 UIView。后续绑定不能覆盖同一实例的首个创建锚点。
- 当前限制为 ASCII 变量名，跳过同一声明路径的同名变量、多变量声明、带属性包装器的声明、普通闭包内部、条件编译块、工厂、隐式 .init 和自定义子类构造。不处理 Storyboard、XIB 或属性 setter 溯源。
- 对上述立即执行的 lazy 闭包，只处理直接声明并在末尾显式返回的同一个 let 常量。圈选定位到内部 label 的构造行，结构键含外层属性名。带捕获列表、返回其他对象或闭包内的可变变量会被跳过。
- 只在完整导入 UIKit 的文件启用。局部导入、私有辅助函数重名及 @inlinable 等不允许引用私有函数的上下文保留原代码。SwiftSyntax 没有完整的跨模块类型解析，遇到跨文件复杂重载仍需以 Xcode 编译为准。
- 保留 `@frozen` 结构体直接声明的存储属性初始值，避免调用文件私有辅助函数。检查当前函数、初始化方法和闭包的形参是否遮蔽调用名。见[类型检查与分片索引实验](build-index.md)。
- 仅在虚拟文件中包装构造调用，返回原实例，不重复求值，不修改 accessibilityIdentifier。已有业务 ID 优先。Swift 结构键包含相对路径、所属声明、变量名和控件类型。手机仅接收其摘要和 site。
- 仅在 iOS 17 及以上主线程绑定。精确位置指向变量名，按安装索引、结构键、原文件摘要和 UTF-8 列核验。多次创建的可见实例标为歧义。唯一创建锚点仍须手动确认复拍。

创建锚点必须携带 `site`。已有业务 ID 的 UIKit 控件即使没有 `site`，也要检查重复实例。主元素重复时仍可提问，修复需重圈唯一目标。旧客户端已经发来的歧义修复安装后会标为未验证。创建票据需要同时核对原安装和本轮安装的索引，并手动确认。原索引已清理时需要重新圈选。详见[身份字段和复拍状态](reliability.md)。

## 查看 Swift 和 OC 的覆盖率

打开任一创建实验后，生成编译映射时会向标准错误输出报告路径。构建缓存根目录的 `creation-coverage.json` 保存最近一次实验映射结果，包含构建 ID、相对路径、静态插桩点数和跳过原因，不保存业务源码或编译参数。

- `coveredFiles / totalFiles` 统计已开启语言中，至少有一个创建插桩点的文件数与已登记宿主源码文件数之比。分母包含没有 UIKit 控件的文件。`anchors` 是静态插桩点数，运行时可能因类型检查或业务 ID 优先而不采用。
- `outcome` 为 `complete` 表示映射阶段结束，后续编译、安装和运行另行验证。`failed` 时数字可能不完整。`unregistered` 或 `noSourceRoot` 表示缺少宿主登记或源码根目录。
- `skipped` 分文件和全局汇总诊断次数。缺少工具或参数时检查 `missingSwiftParser`、`missingArguments`、`clangError`。Swift 解析与兼容性问题见 `syntaxError`、`noFullUIKitImport`、`helperConflict`、`shadowedType`、`frozenStorage`、`unsupportedContext`。重复声明见 `duplicateName`。无法确认的 OC 类型、宏或过短语句见 `unverifiedViewType`、`macroOrContext`、`shortStatement`。无已支持构造且无具体诊断时标记为 `noSupportedCreation`。
- 混编测试中 3 个文件有 2 个生成映射，共 7 个插桩点，未提供参数的第三个文件标记为 `missingArguments`。

## 验证

```sh
python3 -m unittest discover -s Tests -p test_swift_creation.py -v
python3 Tests/verify_sites.py
python3 -m unittest discover -s Tests -v
```

Linux 使用 Swift 6.0.3、SwiftParser、SwiftSyntax，配合 libclang 19 和 Python clang 19.1.7 或 [CI 的 libclang 18.1.1](ci.md)。两套环境全量各通过 330 项，包含 5 项 Swift 创建定位和 14 项 OC 创建定位测试。VFS 测试使用真实 Swift 编译器和项目绑定代码，模拟已登记源码范围，以测试模块替代 UIKit 和 Objective-C 关联存储。Linux 测试直接定位 swiftc，并用 Swift Foundation 读取 Market 工程，macOS 继续使用 xcrun 和 plutil。

在 Mac 上按[两次安装的模拟器检查](ci.md#在模拟器上验证两次安装)验证真实 UIKit 和 Swift 绑定符号链接。测试单独编译 [Swift 标签](../Tests/Fixtures/Creation/SwiftLabel.swift)，覆盖安装后核对 `title` 的新行列、稳定的创建键和手动复拍证明。联合测试同时启用 OC 实验，因此需要 libclang。

Market 和 Bookshelf 的 `check-device-build` 在 Linux 缺少 xcodebuild 时停止。真机上仍需分别圈选上述两个控件，设置业务 ID 后复测，再移动源码行和重复创建同一控件，核对过期位置、实例歧义和手动复拍。
