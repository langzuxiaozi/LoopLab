# 在 iPhone 上圈选界面，让 Codex 改代码，再回到原页验收

我在「行旅手记」里做了个小测试。先把旅行指南列表上的「杭州漫游」改成「杭州漫步」，再把龙井村详情页的「散步笔记」改成「漫步手记」。

这两行代码都在 `JournalView.swift` 里，打开文件搜一下就能改完。我想试试，如果我只在手机上圈出这两个标题，写下要改成什么，剩下的工作能不能交给 Mac。等新包装好，我还想回到龙井村看一眼，觉得颜色不合适，就在原来的标注下再补一句。

之前看过 [QUARE](https://getquare.com/) 的产品演示，我照着自己平时用 Codex 写 iOS 代码的习惯，做了个叫 [LoopLab](https://github.com/langzuxiaozi/LoopLab) 的工具。这篇记录对应 [v0.1.0](https://github.com/langzuxiaozi/LoopLab/releases/tag/v0.1.0)，用到的示例工程和测试都在仓库里。

> 想跟着源码动手，可以从[八章技术教程](../learn/README.md)开始。本文保留 v0.1.0 的开发过程。[第 5 章](../learn/05-uikit.md)和[第 6 章](../learn/06-identity.md)另讲实验分支上 Swift 与 Objective-C 的 UIKit 创建定位和跨版本校验。

**章节导航**

1. [给指定的 App Target 加上标注工具](#先把标注工具装进开发包)
2. [保存选区，排除只碰到框边的控件](#圈选发生在截图上控件位置得提前拿到)
3. [从 SwiftUI 的 Text 找到源码行](#一个-swiftui-的-text-对应哪行代码)
4. [排查 Xcode 增量编译漏掉的 15 个 Text](#索引里有-15-个-text编译出来一个都没有)
5. [手机发送后，怎样唤醒 Codex](#手机点了发送谁来叫醒-codex)
6. [两条标注一起编译，单独退回一条](#同一个文件改两处怎么只退回其中一处)
7. [恢复详情页并核对复拍结果](#装完包怎么回到龙井村)
8. [在本地复现这次修改](#在本地复现这个例子)

我在列表页和详情页各存了一条草稿，最后在「我的标注」里一起发给 Codex。

Mac 把两处修改一起编进了同一个包。看完第一轮的结果，我接受了列表页的修改，只把详情页退回去，补了一句「保留文案，标题改成蓝色」。

<p align="center">
  <a href="../images/annotation-flow.svg"><img src="../images/annotation-flow.svg" width="440" alt="手机一起发送两条标注，Mac 同步并唤醒 Codex，合并构建后逐页复拍。验收时只将退回的那条送入下一轮。"></a>
</p>

<details>
<summary>展开可缩放的 Mermaid 流程图</summary>

```mermaid
flowchart TD
    phone["发送两条标注"] --> sync["Mac 同步批次"]
    sync --> turn["App Server<br/>唤醒专用线程"]
    turn --> edit["Codex 通过 MCP<br/>领取本批标注"]
    edit --> reply["改码并逐条答复"]
    reply --> build["合并编译安装"]
    build --> capture["逐页恢复和复拍"]
    capture --> review{"逐条验收"}
    review -->|接受| done["关闭这一条"]
    review -->|退回| revise["给原标注追加要求"]
    revise --> sync
```

</details>

这次修改里，有两个细节影响了后面的实现。详情页标题是个没有 `accessibilityIdentifier` 的 SwiftUI `Text`。等到第二轮，连第一张截图里的「散步笔记」这几个字，在源码里也已经搜不到了。

## 先把标注工具装进开发包

最初我考虑过把标注组件做成一个 SDK。每换一个项目就要加一次依赖，再找地方初始化。有的工程用 `AppDelegate`，有的用 SwiftUI 的 `App`。我想把这些改动都留在调试工具里。

现在我把这部分放在 Mac 的构建脚本里。先通过 `xcodebuild -showBuildSettings` 读取所选 Target 的 Debug 配置，再按宿主的 SDK、架构和最低部署版本，用 `swiftc` 编译标注组件，用 `clang` 编译一个 Objective-C 启动入口。最后把这两个目标文件交给链接器。

启动入口只有十几行，放在 [Bootstrap.m](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/Bootstrap.m#L5-L15) 里。

```objc
#import <UIKit/UIKit.h>

extern void LoopLabStart(void);

__attribute__((constructor)) static void LLRegister(void) {
    @autoreleasepool {
        // 这里只注册通知。构造函数执行时，业务窗口可能还没创建。
        [[NSNotificationCenter defaultCenter]
            addObserverForName:UIApplicationDidFinishLaunchingNotification
                        object:nil
                         queue:[NSOperationQueue mainQueue]
                    usingBlock:^(__unused NSNotification *event) {
            // 等启动通知处理完，再回主队列初始化标注工具。
            dispatch_async(dispatch_get_main_queue(), ^{
                LoopLabStart();
            });
        }];
    }
}
```

单 Target 工程里，直接追加 `OTHER_LDFLAGS` 就能跑起来。换成带 CocoaPods 的 workspace，得留意这条命令还会构建哪些东西。一条 Scheme 可以同时编译两个 App，Pod 自己也有 Target。把两个目标文件直接追加到整次构建，其他产品也可能拿到这组参数。

我在 [xcode.py](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/xcode.py#L142-L148) 里用了 Xcode 构建设置的嵌套变量展开。下面是生成链接参数的部分。

```python
# key 来自所选 App 的构建设置，包含平台、产品类型、工程名和 Target 名。
key = b["LOOPLAB_SCOPE"]
args = [
    # 只为选中的 App 定义这一组链接对象。
    f'LL_LINK_{key}="{module}" "{bootstrap}"',
    # 每个 Target 用自己的作用域查找变量，保留原来的 Pod 和框架链接参数。
    'OTHER_LDFLAGS=$(inherited) $(LL_LINK_$(LOOPLAB_SCOPE))',
]
```

为了验证这件事，我在[多 Target 测试工程](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tests/verify_targets.py#L13-L47)里放了两个 App，叫 Harbor East 和 Harbor West，共用一个 Scheme。先选 East 构建，检查两个 App 的二进制，然后换 West 再跑一次。每次都要确认两个 App 确实生成了，只有被选中的那个包含 `_LoopLabStart` 和 SwiftUI 定位符号。

用 Xcode 正常打开原工程编译，构建命令里没有这两个目标文件，App 里也就没有标注按钮。

## 圈选发生在截图上，控件位置得提前拿到

列表页框选 → 详情页框选 → 一起发送

<p align="center">
  <a href="../images/annotate-list.png"><img src="../images/annotate-list.png" width="264" alt="旅行指南列表中框选杭州漫游"></a>
  <a href="../images/annotate-detail.png"><img src="../images/annotate-detail.png" width="264" alt="龙井村详情中框选散步笔记"></a>
  <a href="../images/batch.png"><img src="../images/batch.png" width="264" alt="我的标注中选中两页的草稿"></a>
</p>

我点手机侧边的铅笔按钮时，[Host.swift](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Overlay/Host.swift#L258-L283) 会先冻结业务窗口的画面，同时记录可用的控件信息、浏览地址和滚动位置，再打开编辑器。

如果等写完备注再去拿控件位置，键盘可能已经顶起了页面。用户画框时看到的图和程序拿到的坐标就对不上了。

保存时我把选区和截图边界求交，再用截图宽高把坐标归一化。同一个 UUID 下会有四个文件。

```text
<id>.base.png    原始画面，后面几轮都可以拿它做对比
<id>.png         带框选或笔迹的画面
<id>.crop.png    选区裁图
<id>.json        备注、选区、候选控件、页面位置和安装版本
```

[`Store.swift`](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Overlay/Store.swift#L240-L294) 先把三个 PNG 分别原子写入，最后再写 JSON。Mac 同步时看到这条记录，附件已经写完了。保存草稿和发送也分开处理，点发送才会把选中的 ID 写进提交清单。如果清单写入失败，原来的草稿还在，重试时沿用同一个 ID。

### 标题下面那一行为什么也被选中了

我在详情页框选「散步笔记」时，框画大一点，下边缘就会碰到正文。早期我用矩形相交来筛选控件。如果标题本身没被识别出来，下面一行正文只要露进来一点，就可能排到第一。

现在 [Capture.swift](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Overlay/Capture.swift#L114-L138) 先做一次中心点判断。轻点一个大控件时，选区中心通常落在控件里。画框圈住一个小控件时，控件中心通常在框里。两种情况都不满足，就丢掉这个候选。

```swift
// frame 是控件的可见区域，mark 是用户的选区，两者已经换算到同一坐标系。
let containsCenter = frame.contains(CGPoint(x: mark.midX, y: mark.midY))
let elementCenter = CGPoint(x: frame.midX, y: frame.midY)
guard containsCenter || mark.contains(elementCenter) else { return nil }
```

剩下的控件按交并比（IoU）、标识信息和框心命中情况加权排序，最多保留六个。整个页面的容器通常也包含框心，但面积太大，交并比很低。一个小按钮即使没有业务 ID，也有机会排在外层容器前面。

弹窗还得单独处理。底下的页面依然在窗口里，我只让最前面那层弹窗里的控件参与定位。对需要遮挡的敏感区域，仍然遍历整个窗口。

## 一个 SwiftUI 的 Text 对应哪行代码

UIKit 里可以从 `UILabel`、`UIButton` 读到一些文本和标识。换成 SwiftUI，遍历 `UIView` 层级，未必能拿到一个单独对应标题的视图。

旅行指南的[练习源码第 484 行](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tests/Fixtures/Pages/JournalView.swift#L484) 就是这么写的。

```swift
Text("散步笔记").font(.title2.bold())
```

我想拿到两份信息。编译时知道这个 `Text` 写在哪个文件、哪一行，运行时知道它实际画在屏幕的哪个位置。两边用同一个标记关联。

### 编译时用 SwiftSyntax 找声明

[分析程序](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/Sites.swift#L131-L165) 使用 Xcode 工具链里的 SwiftParser 和 SwiftSyntax。遇到一串修饰符，先沿着调用链往左找构造表达式，记录 `Text` 的位置，再找到整条表达式结束的位置。

对于上面的例子，编译器最终看到的代码大致如下。为了便于阅读，我把实际生成的字符串换成了变量名。

```swift
Text("散步笔记")
    .font(.title2.bold())
    // 追加在原有修饰链末尾，记录排版后的区域。
    .__ll6View(sourceSite, elementKey)
```

这里不能见到 `Text(` 就追加修饰符。例如一个局部变量明确要求 `Text` 类型，附加背景后返回的是 `some View`，原来能通过的代码就可能编不过了。所以我只处理能确认上下文的视图声明和布局闭包。遇到已经设置的 `accessibilityIdentifier`，优先保留原来的标识。

### 运行时让 SwiftUI 帮我算位置

`__ll6View` 会在背景里放一个透明的 `UIViewRepresentable`。布局由 SwiftUI 自己计算，标记视图不响应触摸，也不参与 VoiceOver 导航。

[Marker.swift](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/Marker.swift#L8-L22) 里有一个容易漏掉的细节。

```swift
func updateUIView(_ view: UIView, context: Context) {
    // 列表滚动后，同一个 UIView 可能已经对应另一条数据。
    // 如果只在 makeUIView 里赋值，读到的可能还是上一行的标识。
    view.layer.name = tag
}
```

拿[地点列表](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tests/Fixtures/Pages/JournalView.swift#L410-L431)来说，去掉图片、按钮样式和布局细节，剩下的代码大致是这样。

```swift
ForEach(places) { place in
    HStack {
        Text(place.name)
        Text(place.walk)
    }
    .accessibilityIdentifier("guide.place.\(place.id)")
}
```

龙井村和孤山的名字出自同一个 `Text(place.name)`。源码位置可以告诉我该去哪里看，无法单独回答用户点的是哪个地点。

对于能解析的写法，我会检查父行标识里的插值是否来自当前 `ForEach` 元素的稳定身份，再把它和子控件关联。数组下标会随排序变化，不能拿它认定是同一个地点。缺少可靠的行身份时，保留模板位置和截图供判断。

### 第二轮改颜色，第一轮的行号还能用吗

我把当前版本的源码位置和跨版本查找控件时用的标识分开存。

| 值 | 生成依据 | 用途 |
| --- | --- | --- |
| [`site`](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/instrument.py#L74-L95) | 相对路径、文件内容摘要、声明的字节偏移 | 在某次安装的索引中查找源码位置 |
| [`elementKey`](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/instrument.py#L65-L71) | 相对路径、视图结构、构造类型、同组序号和数量 | 文案或行号变化后，尝试关联同一个控件 |

[测试用例](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tests/verify_sites.py#L95-L130) 在源码开头加了一行带中文和 Emoji 的注释，顺便改掉两个标题。列表标题从第 375 行移到第 376 行，详情标题从第 484 行移到第 485 行。重新解析后，两个标题各自的 `elementKey` 保持不变，`site` 都更新了。

Mac 收到标注时，先根据 `installID` 读取当次安装的索引，再[核对文件摘要和对应行列上的构造词](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/source_locations.py#L78-L120)。这里的列号按 UTF-8 字节计算，前面有中文时直接拿 Swift 的字符数做偏移就会出错。

如果文件在这期间已经改过，旧索引里的位置就不能再标成精确命中。我会退回到授权源码范围内查找候选，让 Codex 结合选区和附近的代码判断。

## 索引里有 15 个 Text，编译出来一个都没有

前面多出来的 `.__ll6View(...)` 只写在临时文件里。我用 LLVM 的 VFS Overlay 把源码路径映射到临时副本。下面这份 JSON 省略了其他文件，路径也做了简化。

```json
{
  "version": 0,
  "use-external-names": false,
  "roots": [
    {
      "type": "file",
      "name": "/project/JournalView.swift",
      "external-contents": "/build/mapped/JournalView.swift"
    }
  ]
}
```

Swift 编译时通过 `-vfsoverlay` 传入映射文件，Objective-C 用 Clang 的 `-ivfsoverlay`。Xcode 工程里还是原来的文件引用，平时打开 `JournalView.swift` 也看不到这些调试代码。

第一次在真机上查标题定位偏差时，我先看了框选区域，又翻了 Mac 上这次构建的索引。索引里有 15 个没写业务 ID 的 `Text`，对应的临时 Swift 文件里也有标记。最后去搜 App 包里的二进制，一个都没找到。

手机上的标注按钮明明能打开。再回头看构建过程，标注按钮来自额外链接进去的目标文件，标题上的透明背景却得靠业务 Swift 文件重新编译才能生成。前者正常，后者完全可能是旧的。

### 临时源码变了，Xcode 还在用旧的编译结果

那次我改了 SwiftSyntax 的解析规则，业务源码没动，传给 `-vfsoverlay` 的文件路径也没变。临时文件内容更新了，Xcode 增量构建时仍然用了上一次的编译结果。

每次清空 DerivedData 能绕开这个问题，但开发里大部分时候只改一两行文案。我想保留增量编译，就把编译器实际会读到的临时源码内容纳入了编译参数。

[这段实现](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/instrument.py#L182-L243) 会按固定顺序，把原文件路径和临时文件的内容摘要依次写进一个 SHA-256 计算器。最终生成一个 Swift 编译条件。

```python
# content 是附加了标记和辅助定义的临时源码。
# 逐文件计算，避免把整个工程的源码再拼成一个大字符串。
inputs_digest.update(str(original).encode() + b"\0")
inputs_digest.update(hashlib.sha256(content).digest())

# 全部文件处理完后，用摘要生成本轮编译参数。
fingerprint = "LOOPLAB_VFS_" + inputs_digest.hexdigest()
flag = f'-vfsoverlay "{overlay}" -D{fingerprint}'
```

我特意没用每次安装时新生成的 UUID。否则即便所有编译输入都一样，参数也会跟着变，每次安装都会让这部分缓存失效。

后来我写了一个[回归测试](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tests/verify_incremental.py#L28-L55)，固定业务源码，连续三次使用同一份构建缓存。第一次模拟只识别显式 ID 的旧规则，第二次启用新规则，第三次什么都不改，再构建一次。

| 构建 | 索引中的位置总数 | 其中无显式 ID 的 Text |
| --- | ---: | ---: |
| 旧规则 | 16 | 0 |
| 换成新规则 | 41 | 19 |
| 保持新规则再构建一次 | 41 | 19 |

上表来自发布版的 Voyage 样例，和最初出问题时的工程版本不同。测试会读 `Voyage.app/Voyage` 和可能存在的 `Voyage.debug.dylib`，逐项检查索引里的位置标记和 `Text` 结构键有没有进入产物。只看 `BUILD SUCCEEDED`，这个用例在出问题时也能通过。

### 同一个文件，`/tmp` 和 `/private/tmp` 两种写法

整理开源版本时，我把工程拷贝到临时目录，从空的构建缓存开始跑多 Target 测试。`_LoopLabStart` 在，SwiftUI 标记又不见了。

这次没旧缓存可复用。我把 VFS 映射里的 `name` 和 Swift 编译命令里的源文件路径并排放在一起，差了一个 `/private` 前缀。把中间的随机目录名简化后，大概是这样。

```text
Python 写入映射的路径   /private/tmp/LoopLab/Voyage/JournalView.swift
Xcode 交给编译器的路径  /tmp/LoopLab/Voyage/JournalView.swift
```

在这台 Mac 上，两条路径指向同一个文件。但在这次构建里，编译器用第二种写法去查映射，没命中第一条，于是读到了原始源码。

我在 [`_compiler_paths`](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/instrument.py#L156-L179) 里读取 Xcode 的 `SRCROOT`，解析出物理目录。只有两种路径写法不同时，才遍历已经授权的映射项，逐个确认别名指向原文件，再补一条映射。新增的路径也参与上面的摘要计算。

修完后我查了四个示例的最终产物。Voyage 的 41 个、Market 的 20 个、Cart 的 22 个、Bookshelf 的 5 个位置标记都能找到。普通 Release 构建也单独查了一遍，确认没有带上标注组件。

现在碰到类似的问题，我先从索引里挑一个没命中的标记，直接在主二进制和 `debug.dylib` 里搜。搜得到，再查手机上的布局和选区。搜不到，就去翻编译命令，看对应文件有没有重编、路径能不能命中映射。

## 手机点了发送，谁来叫醒 Codex

最早我在手机上发完标注，还得回电脑给 Codex 发一句「读取最新标注」。后来接了 MCP，可以用工具领任务、汇报进度，但一个空闲的会话不会因为手机写了一份文件就自己开始下一轮。

现在 Mac 上有个 Python 进程定期同步设备数据，发现新批次就发起一轮 Codex 调用。

### 从开发 App 的容器里同步文件

标注放在 App 数据容器下的 `Library/Application Support/LoopLab/v1/`。在模拟器上我用 `simctl get_app_container` 获取目录。真机上通过配对的 Mac 调用 `devicectl`，下面是读取文件时的命令形式。

```bash
# DEVICE_ID 和 BUNDLE_ID 取自工作台当前选择的设备和开发包。
# SOURCE 是 App 数据容器内的相对路径，DESTINATION 是 Mac 上的临时路径。
xcrun devicectl device copy from \
  --device "$DEVICE_ID" \
  --domain-type appDataContainer \
  --domain-identifier "$BUNDLE_ID" \
  --source "$SOURCE" \
  --destination "$DESTINATION"
```

初期直接同步整个标注目录，随着历史截图增加，每次都要重复搬运很多 PNG。现在支持增量传输的开发包会生成一份清单。Mac 先取清单，复用已经校验过的文件，对新传来的附件核对大小和 SHA-256。PNG 还要检查末尾的 `IEND`，JSON 要能正常解析。

如果拷贝到一半手机掉线，[这次同步](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/transfer.py#L57-L102) 就不会把半批附件交给任务队列。手机上显示「已提交」时，表示本地已经写好发送清单。等 Mac 同步完成、Codex 真正领走任务，收件箱才显示相应的进度。

### App Server 发起回合，MCP 负责领取

我给真机工程单独绑定了一个 Codex 线程。监听进程通过 `codex app-server --stdio` 和 App Server 通信，第一次用 `thread/start`，重启后[用保存的线程 ID 调 `thread/resume`](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/native_rpc.py#L162-L195)。

手机一次发出两条标注，Mac 只调用一次 [`turn/start`](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/native_rpc.py#L210-L214)。这一次的调用顺序大致如下。

```text
Mac 监听进程    同步提交清单，冻结这一批的标注 ID 和轮次
App Server     turn/start，通知专用线程处理指定的 send_id
Codex → MCP    quare_inbox_next，领取这一批标注
Codex → MCP    quare_inbox_show，按需补看截图和之前的答复
Codex → MCP    quare_inbox_progress，汇报当前步骤和准备修改的文件
Codex          修改授权范围内的业务源码
Codex → MCP    quare_inbox_resolve，逐条提交答复
Mac 调度程序    最后一条答复到齐，检查差异，构建并安装
```

这几个 `quare_*` 工具是我在 [LoopLab 的 MCP 服务](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/mcp_stdio.py#L20-L47)里实现的。我没有验证过它们和 QUARE 官方服务的协议兼容性。

唤醒消息只包含固定指令和 `send_id`。用户写的备注、图片和历史记录等到领取成功后，再从 MCP 返回。另有一个 `quare_status` 用于确认当前项目、设备和会话归属，不会领取任务。

监听进程有个麻烦的退出时机。假设 `turn/start` 已经发出去，App Server 也收到了，但响应还没回来，进程就退出了。这时重启，如果看见「尚未领取」就重新调用一次，可能多消耗一次模型额度，还可能有两个回合在改同一份源码。

所以我在[发请求之前](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/native_agent.py#L86-L115)先把本次投递 ID 和时间写进队列。重启后遇到结果未知的记录，停下来核对。代价是如果进程恰好在写完记录、还没发请求时退出，这一批也得人工确认才能重试。

用户可以在终端前台监听，也可以从 Mac 工作台开启当前登录期间的 `launchd` 服务。关闭工作台窗口后，已经开启的后台服务仍然会处理手机发来的任务。不同设备各自保存队列和回执，指向同一份源码时串行处理。

## 同一个文件改两处，怎么只退回其中一处

回到开头的两个标题。它们在同一份 `JournalView.swift` 里，编译可以一起做，验收却要分开记。

我把用户点一次发送选中的条目收进一个批次，每批最多 8 条。[创建批次](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/sends.py#L70-L83)时就记下每条标注接下来要处理的轮次。拿 A、B 代替 UUID，第一次发送和退回后的两批数据可以简化成这样。

```json
[
  { "id": "batch-1", "revisions": { "A": 1, "B": 1 } },
  { "id": "batch-2", "revisions": { "B": 2 } }
]
```

第一次领取时，Mac 备份授权范围内的源码，记录每个文件的摘要。Codex 报告某条已经修复时，[`sends.py`](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/sends.py#L429-L490) 会对照实际差异检查它提交的文件列表。第一条答复先保存，收到最后一条再复核整个批次。有修复才编译，如果全是提问，就直接回传答复。

假如改 B 时顺手把 A 的文案改回去了，只要 B 的修改还在，`JournalView.swift` 的摘要照样会变。文件级校验能发现「说改了这个文件，文件却没变」，但无法证明同一文件里的两条要求都实现了。我还得分别看两个页面。

原图 → 第一轮改文案 → 第二轮改颜色

<p align="center">
  <a href="../images/before.png"><img src="../images/before.png" width="264" alt="原始标题散步笔记"></a>
  <a href="../images/round-one.png"><img src="../images/round-one.png" width="264" alt="第一轮标题改为漫步手记"></a>
  <a href="../images/round-two.png"><img src="../images/round-two.png" width="264" alt="第二轮仅把漫步手记改成蓝色"></a>
</p>

工作台用 SwiftUI 和 AppKit 写的。下面是用示例会话数据渲染的画面，左侧的列表标题已经验收，右侧还保留着详情页的两轮对话。

[![LoopLab 工作台并排展示龙井村详情原图和第二轮结果，列表项已完成，详情项待验收](../images/workbench.png)](../images/workbench.png)

退回 B 时，原批次保持关闭。B 保留原来的标注 ID，补充意见进入下一轮，A 不再进入领取清单。验收时先找到对应的标注，再[检查当前轮次](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/workflow.py#L135-L148)。即使设备重连后又同步了一次第一轮的退回记录，也不会把第二轮误判成已退回。

## 装完包，怎么回到龙井村

新包启动后经常停在首页。原来打开的详情页、SwiftUI 的 `@State` 和列表滚动位置，都可能已经丢了。

旅行指南有自己的浏览状态恢复逻辑。我给它登记了只读的 `voyage-browse` 启动参数。启动时把保存的浏览地址交给 App，由业务代码决定怎样回到相应的列表、详情页或弹窗。可用入口在 Mac 上的 [BrowseProfiles.json](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/BrowseProfiles.json#L2-L8) 里登记。

换到一个没有这类入口的 App，临时链接依然能把标注按钮加进去。至于登录后要经过哪些页面、加载哪些数据才能进入详情，单靠窗口截图推不出来。

对于能从 UIKit 读到的状态，我会尝试保存选中的 Tab、可验证的导航栈和滚动位置。动态列表还要多记两个值，目标行的稳定锚点，以及这一行距视口顶部的距离。

比如标注时，龙井村那一行在屏幕顶部下方 40pt。新包启动后，列表前面多了两条数据。这时把 `contentOffset` 恢复到原来的数值，看到的可能是另一个地点。有稳定锚点时，就重新找到龙井村，把它放到距顶部 40pt 的位置。

两页共用一次安装。[`pages.py`](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/pages.py#L96-L183) 按标注时间生成复拍计划，把相同浏览地址的标注归在一起。第一页的恢复参数随安装后的首次启动传进去。等这一页的结果核对完，Mac 用同一个安装包重新启动 App，带上下一页的参数。

Mac 收到新 PNG 时，还要等对应的 `.match.json`。以这次详情页为例，[复拍校验](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tools/workflow.py#L21-L75)要确认它属于 B 的第二轮、来自本轮安装的包、浏览地址也能对上。如果原标注带了源码标记，还要拿新截图命中的 `site` 去查新包的索引。直接要求新旧 `site` 相等，改过文案的那一轮反而过不了校验。

页面恢复超过 45 秒，或者用户已经手动介入，自动翻页就停下来。用户可以自己回到原页补拍。我没做按坐标重放点击，列表数据更新以后，同一个坐标下面可能已经换了个按钮。

## 在本地复现这个例子

我把当时的两页界面留成了练习工程。仓库里 Voyage 主示例的详情标题后来改成了「漫游札记」，直接运行主工程，看到的文案会和文章开头不同。

下面的命令需要 Apple 芯片 Mac、macOS 15.6 或更高版本、完整 Xcode 和系统 Python 3。先把工作台编出来，再生成一份和截图起点一致的工程。

```bash
# 固定在文章使用的版本，后续主分支改动不影响练习。
git clone --branch v0.1.0 https://github.com/langzuxiaozi/LoopLab.git
cd LoopLab
Tools/build-mac

# 输出的是新建的练习目录。用 workspace 打开，带上示例里的本地依赖。
SAMPLE="$(Tools/practice --pages)"
open "$SAMPLE/Voyage.xcworkspace"
```

如果只想看定位和编译的测试结果，不用连手机，也不用登录 Codex。在仓库根目录跑下面三个脚本就行。

```bash
# 在内存中修改标题并插入注释，检查行号、site 和结构键的变化。
/usr/bin/python3 -B Tests/verify_sites.py

# 保留构建缓存，切换解析规则，检查实际编译产物。
/usr/bin/python3 -B Tests/verify_incremental.py

# 同一 Scheme 交叉选取两个 App，检查标注入口和定位标记。
/usr/bin/python3 -B Tests/verify_targets.py
```

如果想看项目文件多了以后，枚举源码和计算摘要要占多少内存，仓库里还留了一个[混编工程测试](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/Tests/verify_mixed_build.py#L30-L69)，运行它需要 Ruby 和 `xcodeproj`。脚本临时生成 Swift 和 Objective-C 文件，连同书架示例一共有 1055 个业务文件，约 16.5 MiB。我用 `tracemalloc` 测到这一步 Python 的分配峰值约为 782 KiB，没算 SwiftSyntax 解析进程和 Xcode 编译占用的内存。

整理 `v0.1.0` 时，独立目录里的 280 项单元测试全部通过，Mac 工作台、四个未签名的 iOS 示例和两套 UI 测试包也都编译通过了。多页标注和逐项退回在开发期间用真机跑过。这次整理发布副本时没有重新跑真机流程或执行 UI 测试。

### 在真机上试两轮修改

运行 `./启动真机工作台.command`，选择刚才生成的 workspace、`Voyage` Target、业务源码目录、签名团队和测试设备。标注设备需要 iOS 17 或更高版本。

练习工程有独立目录，默认却沿用示例的 Bundle ID。安装前先核对会不会覆盖手机上的同名 App。复制后的工作区路径也变了，用内置浏览入口时需要同步核对登记路径和 Bundle ID，否则可能要手动回到详情页。

安装开发副本并收到启动回执后，再接入已经登录的 Codex CLI。

```bash
# 在当前仓库生成项目级 MCP 配置，检查配置并在 Codex 中信任该项目。
Tools/connect-codex

# 自检会调用模型。绑定专用线程后，保持这个终端运行即可监听。
Tools/phone-agent activate
Tools/phone-agent listen
```

我建议第一次用示例数据试。选区外的内容可能出现在整屏截图里，标注、截图和相关源码也可能随任务发给模型服务。自动处理会实际改动授权的业务文件。

打开「旅行指南」，按文章开头的顺序标注列表和龙井村详情。第二轮只写「保留文案，标题改成蓝色」，不用再圈一次。等新包装好，可以顺手看一眼列表页。「杭州漫步」应该还在，列表那条标注也应该仍然只有一轮记录。

[回到项目首页](../../README.md) · [CSDN 版本](https://blog.csdn.net/langzxz/article/details/173154680) · [28 秒截图演示](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/docs/media/looplab.mp4) · [安装与使用指南](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/docs/guide.md) · [MIT 许可证](https://github.com/langzuxiaozi/LoopLab/blob/v0.1.0/LICENSE)
