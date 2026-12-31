# LoopLab

**在 iPhone 上圈出要改的界面，回到同一页验收。**

[English](README_EN.md) · [八章源码教程](docs/learn/README.md) · [28 秒演示](docs/media/looplab.mp4) · [离线交互预览](docs/demo.html) · [配置与验证](docs/guide.md) · [技术实现与开发记录](docs/articles/how-looplab-works.md)

LoopLab 是一个用真实 iOS 工程讲解编译、界面定位和自动复拍的教学项目，包含 macOS 工作台和手机标注工具。在开发版 App 里写下修改要求，已授权的 Codex 会话可以结合截图和源码位置修改代码。Mac 负责构建、安装和复拍，你可以在手机或 Mac 上逐条对比结果。

[![LoopLab 工作台并排展示龙井村详情的原图和第二轮蓝色标题，右侧是两轮示例对话](docs/images/workbench.png)](docs/media/looplab.mp4)

## 跟着源码学 LoopLab

[八章教程与综合练习](docs/learn/README.md)从两个问题开始。圈住「杭州漫游」，怎么找到写这四个字的 `Text`？圈住一件商品的价格，代码里既没有这个金额，也没有业务 ID，怎么找到它的 `UILabel`？每章都有流程图、源码行链接和可在本地复现的实验。

| 学习路线 | 章节 | 可以验证的现象 |
| --- | --- | --- |
| 开发包怎样生成 | [01 注入与链接](docs/learn/01-injection.md) · [02 语法分析](docs/learn/02-syntax.md) · [03 VFS 与增量编译](docs/learn/03-vfs.md) | 业务源码没变，编译器仍能读到新标记 |
| 从屏幕找到代码 | [04 SwiftUI](docs/learn/04-swiftui.md) · [05 Swift 与 OC 的 UIKit](docs/learn/05-uikit.md) · [06 跨版本定位](docs/learn/06-identity.md) | 同一个创建位置可以对应多个可见实例 |
| 改完如何验收 | [07 MCP 与逐条退回](docs/learn/07-workflow.md) · [08 真机同步与复拍](docs/learn/08-device.md) | 同一个文件里两处修改共用一次安装，只有一条进入下一轮 |

没有 Mac 或测试手机也可以从[第 6 章的双版本实验](docs/learn/06-identity.md)开始。在 Linux 上用 Python 给源码加一行注释，观察旧行号怎样失效。要做完整的设备练习，请先读[配置指南](docs/guide.md)。

## 一次发送，分别验收

以「行旅手记」的多页练习为例。想把列表里的「杭州漫游」改为「杭州漫步」，再把龙井村详情的「散步笔记」改为「漫步手记」，可以在两个页面分别保存草稿，一次发送。运行 `Tools/practice --pages` 可生成与演示起点一致的独立工程。主示例的详情标题现为「漫游札记」。

<p align="center">
  <a href="docs/images/annotate-list.png"><img src="docs/images/annotate-list.png" width="240" alt="旅行指南列表中框选杭州漫游"></a>
  <a href="docs/images/annotate-detail.png"><img src="docs/images/annotate-detail.png" width="240" alt="龙井村详情中框选散步笔记"></a>
  <a href="docs/images/batch.png"><img src="docs/images/batch.png" width="240" alt="我的标注中选中两页的草稿"></a>
</p>

同一批次的修改合并构建。列表满意就直接接受，详情还需调整就单独退回，补充「保留文案，标题改成蓝色」。第二轮仍可对照原图和首轮结果。

<p align="center">
  <a href="docs/images/before.png"><img src="docs/images/before.png" width="240" alt="原始标题散步笔记"></a>
  <a href="docs/images/round-one.png"><img src="docs/images/round-one.png" width="240" alt="第一轮标题改为漫步手记"></a>
  <a href="docs/images/round-two.png"><img src="docs/images/round-two.png" width="240" alt="第二轮仅把漫步手记改成蓝色"></a>
</p>

手机画面来自示例 App，工作台使用示例会话数据渲染。视频由截图和双语说明编排，未展示实时编译耗时。下载仓库后可直接用浏览器打开 `docs/demo.html` 切换各轮画面。

## 先试一次本地构建

准备 Apple 芯片 Mac、macOS 15.6 或更高版本、完整 Xcode 和系统 Python 3。示例面向 iOS 17 及以上。以下命令在仓库根目录运行，无需连接手机、开发签名或 Codex 账号。

```zsh
Tools/build-mac
Tools/loop check-device-build --project Voyage/Voyage.xcworkspace \
  --scheme Voyage --target Voyage --source-root Voyage
open .build/LoopLab.app
```

第一条命令生成工作台，第二条输出带标注组件的未签名 Debug 包路径。这个检查包用于验证编译。要实际体验标注，请按照[配置指南](docs/guide.md)选择专用模拟器或已配对的测试手机并安装开发副本。

## 工作原理与边界

- **开发构建**　临时编译参数只对选中的 App Target 生效。业务工程无需添加常驻 SDK。接受修复任务后，Codex 会实际修改授权范围内的源码，建议先用独立工程副本。
- **源码定位**　结合已有标识、SwiftSyntax 声明、控件位置和可用的列表行身份定位。证据不足时返回候选，不把重复文案当作唯一命中。
- **UIKit 创建定位实验**　[Swift](docs/swift-uikit-creation.md) 和 [Objective-C](docs/objc-creation-experiment.md) 两条路径各自默认关闭，保留已有业务 ID。创建锚点能指向声明，属性赋值还要沿源码查找。跨安装复拍需手动核对。
- **会话与设备**　项目级 MCP 服务支持领取、上报进度和逐项答复。任务按工程和设备区分，同一份源码串行处理。真机专用会话可选择在当前登录期间后台监听。
- **页面恢复**　优先使用可校验的浏览状态和应用提供的只读入口。无法确认时需手动回到页面。跨页复拍可能重新启动 App，不自动重放业务点击。
- **数据与费用**　标注可能包含完整页面、源码位置和诊断信息。启用 Codex 后，相关内容可能发送给模型服务并消耗账号额度。仅在允许分享的测试数据上使用。

## 遇到问题时从哪里查

- **无法复拍**　重复的主控件仍可用于提问。修复请重新圈选唯一目标。原控件已删除时，可在手机或 Mac 选择「放弃本轮复拍」，保留修改和历史，结果记为未验证。
- **构建或安装中断**　用 `Tools/loop diagnostics` 查看当前工作台的阶段耗时和失败类型。真机工作台请运行 `LOOPLAB_DATA="$PWD/.loop/phone" Tools/loop diagnostics`。参见[状态与排障](docs/reliability.md)和[写回恢复](docs/write-recovery.md)。
- **跟着测试读源码**　从[大工程索引与单文件解析实验](docs/build-index.md)了解五万个创建点的处理，再看[Linux 与 macOS 回归检查](docs/ci.md)各自覆盖哪些环节。

## 技术实现与开发记录

[在 iPhone 上圈选界面，让 Codex 改代码，再回到原页验收](docs/articles/how-looplab-works.md)

两条标注都指向 `JournalView.swift`。我把两处修改编进同一个包，在手机上接受了列表页的改动，只退回详情页。文中记录了怎么从选区找到 SwiftUI 源码、唤醒 Codex、装完包后逐页复拍。中途还遇到过一次增量编译的问题，索引里有 15 个 `Text`，在 App 里却一个标记都找不到。

[SwiftUI 源码定位](docs/articles/how-looplab-works.md#一个-swiftui-的-text-对应哪行代码) · [增量编译排查](docs/articles/how-looplab-works.md#索引里有-15-个-text编译出来一个都没有) · [本地复现](docs/articles/how-looplab-works.md#在本地复现这个例子) · [CSDN 版本](https://blog.csdn.net/langzxz/article/details/173154680)

## 从哪里读代码

| 入口 | 内容 |
| --- | --- |
| [Mac](Mac/) · [Shared](Shared/) | 工程与设备选择、批次、对话和对比验收 |
| [Overlay](Overlay/) | 手机标注、草稿、收件箱、页面恢复与复拍 |
| [Tools](Tools/) · [Skills](Skills/) | 构建、源码映射、文件传输、MCP 和专用会话 |
| [Demo](Demo/) · [Voyage](Voyage/) · [Bookshelf](Bookshelf/) · [Market](Market/) | 购物车、旅行指南、混编书架和多页面市集 |
| [Tests](Tests/) | 单元测试、独立夹具、Xcode 集成检查与 UI 测试 |

[运行测试与排查问题](docs/guide.md#checks) · [查看英文说明](README_EN.md)

## 开源协议

LoopLab 采用 [MIT 许可证](LICENSE)。
