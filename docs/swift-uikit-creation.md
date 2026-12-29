# Swift/UIKit 无业务 ID 创建定位（实验）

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
    private let titleLabel = UILabel()
    override func viewDidLoad() {
        super.viewDidLoad()
        titleLabel.frame = CGRect(x: 24, y: 120, width: 280, height: 44)
        titleLabel.text = "商品名称"
        view.addSubview(titleLabel)

        let action = UIButton(type: .system)
        action.frame = CGRect(x: 24, y: 180, width: 120, height: 44)
        action.setTitle("查看详情", for: .normal)
        view.addSubview(action)
    }
}
```

- 支持 UIView、UILabel、UIButton、UIImageView、UIStackView 等 16 个常用类型，完整列表见 [UIKitSites.views](../Tools/Sites.swift)。SwiftSyntax 只核对语法，绑定时还会检查运行对象是否为 UIView。
- 当前限制为 ASCII 变量名，跳过同一声明路径的同名变量、多变量声明、带属性包装器的声明、闭包内部、条件编译块、工厂、隐式 .init 和自定义子类构造。不处理 Storyboard、XIB 或属性 setter 溯源。
- 仅在虚拟文件中包装构造调用，返回原实例，不重复求值，不修改 accessibilityIdentifier。已有业务 ID 优先。Swift 结构键包含相对路径、所属声明、变量名和控件类型。手机仅接收其摘要和 site。
- 仅在 iOS 17 及以上主线程绑定。精确位置指向变量名，按安装索引、结构键、原文件摘要和 UTF-8 列核验。多次创建的可见实例标为歧义。唯一创建锚点仍须手动确认复拍。

## 验证

```sh
python3 -m unittest discover -s Tests -p test_swift_creation.py -v
python3 Tests/verify_sites.py
python3 -m unittest discover -s Tests -v
```

Linux 使用 Swift 6.0.3、SwiftParser、SwiftSyntax、libclang 19 和 Python clang 19.1.7。新增 3 项测试通过。VFS 测试使用真实 Swift 编译器和项目绑定代码，模拟已登记源码范围，以测试模块替代 UIKit 和 Objective-C 关联存储。原 SwiftUI 样例通过，Linux 上用本地启动脚本将 xcrun 的 Swift 编译器查找和调用转给 swiftc。全量 294 项中 293 项通过，test_market.MarketTests.test_real_target_membership 因缺少 /usr/bin/plutil 报错。

Market 和 Bookshelf 的 check-device-build 在 Linux 缺少 xcodebuild 时停止。仍需在 Mac 上验证 Xcode、真实 UIKit、Swift 绑定符号链接及真机运行。建议分别圈选上述两个控件，设置业务 ID 后复测，再移动源码行和重复创建同一控件，核对过期位置、实例歧义和手动复拍。
