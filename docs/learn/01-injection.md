# 第 1 章　无侵入式注入

[课程目录](README.md) · [下一章](02-syntax.md)

打开 Voyage 的 [列表标题](../../Voyage/Voyage/JournalView.swift#L374-L380)，你能看到 `Text("杭州漫游")`，却看不到启动标注工具的调用。为什么用 LoopLab 构建一次，手机边缘就能出现标注入口？如果同一个工作区还要编译组件库，如何确定它没有把工具也装进去？

本章从一次未签名构建出发，追踪两个目标文件和一个函数名。读完可以自己判断，故障发生在选错 Target、链接失败，还是窗口没有挂载。

## 先把构建和运行分开

编译器将各个编译单元翻译成目标文件，文件里既有机器码，也有还需从别处找到的符号。链接器把这些输入组合起来，解析符号引用，生成可执行文件或动态库。系统加载最终产物后，启动代码才有机会执行。LoopLab 把工具放入开发包的时机就在链接阶段。

这里的“无侵入”限定在**接入标注工具**这一步。宿主不用永久添加 SDK、修改工程引用或手写启动回调。开发包里实际多了代码和一个窗口。后续授权的业务修复仍会编辑磁盘上的业务文件，练习时请用独立副本。

```mermaid
flowchart TD
    A["读取 Debug 构建设置"] --> B["选择唯一宿主"]
    B --> C["swiftc 生成 Markup.o"]
    B --> D["clang 生成 Bootstrap.o"]
    C --> E["宿主链接"]
    D --> E
    E --> F["检查日志与启动符号"]
    F --> G["开发包启动后等待通知"]
    G --> H["按 Scene 挂载工具窗口"]
```

图中最后两步需要实际运行开发包。`check-device-build` 只走到产物检查，不能用它确认屏幕上出现了侧签。

## 1. Scheme 中谁拿到额外的两个文件

先约定两个 Xcode 里的名词。一个 **Target** 描述要生成的一个产品，例如 App 或库。一个 **Scheme** 描述构建、运行和测试时要用哪些目标和配置。这里称承载标注窗口的业务 App 为**宿主**。

在 [Tools/loop 的检查入口](../../Tools/loop#L147-L165)，命令先找工程容器，确定 Scheme 和目标名称，再读取构建设置。Scheme 可以组织多个 Target 一起构建，例如应用、依赖库和配套应用。它的名称不足以确定最终要改动哪一条链接命令。

[build_args 与 settings_rows](../../Tools/xcode.py#L58-L141) 让查询与实际构建共用 Debug 配置和目的地。未签名的设备检查使用 `generic/platform=iOS`。全局强制 `-sdk iphoneos` 可能连带改变其他平台的依赖，脚本让各 Target 按自己的设置选择 SDK。

[app_settings](../../Tools/xcode.py#L72-L115) 先筛选目标平台上的应用产品，再按指定名称消除歧义。它还要求 Xcode 展开后的 `LOOPLAB_SCOPE` 在所有返回行中唯一。这个字符串由[平台、产品类型、工程名和 Target 名](../../Tools/xcode.py#L7-L10)组合而成，转换规则交给 Xcode 处理。即使你准确选中了一个应用，只要另一行展开到相同的键，也不能继续。

[scoped_overrides 的原始代码](../../Tools/xcode.py#L144-L155)值得逐行读。

```python
key=b["LOOPLAB_SCOPE"]
args=[f'LL_LINK_{key}="{module}" "{bootstrap}"',
      'OTHER_LDFLAGS=$(inherited) $(LL_LINK_$(LOOPLAB_SCOPE))']
```

假设所选应用的键是 `APP_A`。Python 只定义了 `LL_LINK_APP_A`，值为两个文件路径。随后 Xcode 在每个 Target 的上下文里展开嵌套变量。应用获取这两个路径，键为 `LIB_B` 的库则去找 `LL_LINK_LIB_B`，本次调用没有给它添加文件。`$(inherited)` 保留原链接选项，例如已有的框架和 `-ObjC`。

这个限制针对额外的链接输入。未签名检查还会传入 `CODE_SIGNING_ALLOWED=NO`，不能据此推断每个构建参数都按 Target 隔离。业务源码允许读取哪些文件，则由[源码范围登记](../../Tools/target_scope.py#L261-L286)另行决定。

## 2. 从两个编译器追踪同一个函数

[compile_overlay](../../Tools/target.py#L448-L511) 在本地缓存生成 `LoopBuild.swift`，写入本轮安装标识、受信任的历史标识和可用的页面恢复配置。接着它再按本轮构建目录读取设置，核对产品名，拼出目标三元组。例如最低部署版本为 17.0 时，设备使用 `arm64-apple-ios17.0`，模拟器另加 `-simulator`。两者即使同为 arm64，目标平台仍有区别。

| 输入 | 编译动作 | 产物承担的工作 |
| --- | --- | --- |
| `Shared/Wire.swift`、`LoopBuild.swift`、`Overlay/*.swift` | `swiftc -parse-as-library -whole-module-optimization -emit-object` | `Markup.o` 提供标注界面、票据结构和启动函数定义 |
| `Tools/Bootstrap.m` | `clang -fobjc-arc -fmodules -c` | `Bootstrap.o` 注册启动通知，引用 Swift 导出的函数 |

`-parse-as-library` 允许这份 Swift 代码与宿主自己的入口共存。`-DDEBUG` 使 [Host.swift](../../Overlay/Host.swift#L1-L11) 中的条件编译代码生效。宿主最低部署版本可以低至 iOS 15，标注启动函数另有 iOS 17 的运行时检查。能链接与能使用标注功能是两个独立条件。

## 3. App 启动时，谁先调用谁

[Bootstrap.m](../../Tools/Bootstrap.m#L5-L19) 中的关键两行如下。

```objc
extern void LoopLabStart(void);
__attribute__((constructor)) static void LLRegister(void) {
```

`extern` 声明一个由别处定义的 C 函数。`constructor` 让加载器在镜像初始化期间调用 `LLRegister`。此时应用窗口可能还没建立，函数只注册 `UIApplicationDidFinishLaunchingNotification` 的观察者。通知到达主队列后，回调再异步调用 `LoopLabStart()`。

Swift 侧通过同名 C 接口接住调用。

```swift
@_cdecl("LoopLabStart")
public func loopLabStart() {
    // 组件跟随宿主最低部署版本编译。旧系统保留正常业务启动，不创建浮窗或启动同步。
    guard #available(iOS 17.0, *) else { return }
    DispatchQueue.main.async { LoopCoordinator.shared.start() }
}
```

这里有两种调用机制。跨语言入口通过 C 符号链接。进入 [LoopCoordinator](../../Overlay/Host.swift#L13-L53) 后，`NSObject` 子类用 `#selector` 注册 Scene 通知，`@objc` 方法可由 Objective-C Runtime 按选择子调用。工具无需交换宿主类的方法实现。

可以把选择子理解成方法名的运行时标识。注册观察者时，通知中心记住接收者和选择子。通知到达时，由接收者的类决定如何响应该消息。`#selector(activated(_:))` 让编译器在此处检查方法引用，重命名后容易发现漏改的调用点。回调再把 `note.object` 转成 `UIWindowScene`，由此确定事件属于哪一个窗口场景。若只观察 App 启动，用户后来打开的第二个场景就可能一直没有入口。

`observing` 防止重复注册。协调器既遍历已经连接的 Scene，也监听之后的激活事件。`ObjectIdentifier(scene)` 让同一个 Scene 只拥有一个工具窗口。断开后从字典移除窗口并清空根控制器。注意 [hitTest](../../Overlay/Host.swift#L56-L67) 的最后一层判断。空闲时命中透明背景会返回 `nil`，业务按钮仍可接收点击。打开工具后根视图接住背景触摸，避免用户在保存备注时点到下层按钮。

## 4. 构建成功后还要找证据

[verify_link](../../Tools/target.py#L349-L389) 读取构建日志，要求链接命令同时拿到两个目标文件，并且只能指向一个允许的产物。某些构建布局把业务代码放进 `Voyage.debug.dylib`，只看主可执行文件就会漏掉它。脚本最后对真实产物运行 `nm -gjU`，检查已定义的外部符号中有 `_LoopLabStart`。单看某处引用了这个名字，无法确认函数实现已进入产物。

在 Mac 上阅读一次已有构建的 `build.log` 时，试着把两种证据分栏。设置回显中出现 `Markup.o` 说明设置值已传入，实际命令中同时出现两个对象的完整路径和正确的 `-o` 输出才说明链接目标符合预期。源码用 `shlex.split` 拆出参数，再从末尾查找 `-o`，既能处理含空格的工程目录，也能避开前面传给子工具的同名选项。它只解析日志，不执行其中的命令。

## 动手实验　制造一次范围冲突

在仓库根目录运行，只需 Python 3.10+。以下练习手工提供两行构建设置，直接调用真实的选择和链接参数生成函数，不启动 Xcode。

```sh
PYTHONPATH=Tools python3 -B - <<'PY'
import xcode
from common import Problem

config = dict(platform="device", target="Voyage")
app = dict(PRODUCT_TYPE=xcode.APP, WRAPPER_EXTENSION="app",
           TARGET_NAME="Voyage", PLATFORM_NAME="iphoneos", CONFIGURATION="Debug",
           PRODUCT_BUNDLE_IDENTIFIER="dev.example.voyage",
           IPHONEOS_DEPLOYMENT_TARGET="17.0", LOOPLAB_SCOPE="APP_A")
lib = dict(LOOPLAB_SCOPE="LIB_B")
rows = [{"buildSettings": app}, {"buildSettings": lib}]
host = xcode.app_settings(rows, config)
print(*xcode.scoped_overrides(config, host, "Markup.o", "Bootstrap.o", True), sep="\n")
lib["LOOPLAB_SCOPE"] = "APP_A"
try:
    xcode.app_settings(rows, config)
except Problem as error:
    print(error)
else:
    raise AssertionError("范围冲突未被拦截")
PY
```

正常会先看到 `LL_LINK_APP_A`、`OTHER_LDFLAGS` 和关闭签名的参数，再看到“无法唯一确定目标的链接范围”。只改了库的键，应用仍然唯一，失败发生在范围校验阶段。若想再走一步，把库的键恢复为 `LIB_B`，将应用的 `CONFIGURATION` 改成 `Release`，观察拒绝原因如何改变。

**暂停一下，给故障分阶段。** 在已经运行过构建的工作台中，用 `Tools/loop diagnostics` 读取[本机阶段摘要](../reliability.md)。找同一构建号下的 `mapping`、`xcodebuild`、`launch` 和 `receipt`。如果编译成功、启动命令已发出、回执却超时，接下来要核实手机运行的是哪个包。跳到[第 8 章](08-device.md)看迟到的回执如何恢复。新工作台可能没有记录，摘要也不会替代设备回执。

**思考题**　如果 `nm` 已找到入口，但没有侧签，应该优先清理编译缓存吗？

**参考答案**　先检查实际启动的是哪一份 App、设备系统版本和当前 Scene 类型，再看通知是否到达、`attach` 是否创建窗口。已定义的符号可以证明入口存在，无法证明这次运行执行到了哪一行。下一章转向另一个问题，窗口知道用户点中了哪个控件，构建时又该怎样为控件找到源码位置？

[下一章 · 源码语法分析](02-syntax.md)
