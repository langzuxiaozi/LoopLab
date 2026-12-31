# LoopLab 使用指南

[中文首页](../README.md) · [八章源码教程](learn/README.md) · [English guide](#english) · [Tests](#checks)

## 第一次使用

1. 在 Apple 芯片 Mac 上选择完整的 Xcode，确认 `xcodebuild -version`、`xcrun --find swiftc` 和 `/usr/bin/python3 --version` 可用。工作台编译目标为 macOS 15.6。标注需要 iOS 17 或更高版本。
2. 在仓库根目录运行 `Tools/build-mac`。保持生成的 `.build/LoopLab.app` 在原处，工作台会按相对位置查找工具和标注组件。
3. 用专用测试工程和设备。安装会覆盖相同 Bundle ID 的 App。练习工程有独立目录，但沿用示例 Bundle ID。不要在同一设备上将它与需要保留的同名安装混用。

### 跟着演示操作

运行 `Tools/practice --pages`，打开输出目录中的 `Voyage.xcworkspace`。它包含两页演示的原始文案。本地 Pod 和 Swift 包随示例提供。请使用工作区，以便 Xcode 加载依赖。

在模拟器上可先运行普通 App 查看页面。要使用标注组件，先启动一台专用 iPhone 模拟器，再用以下命令安装开发包。将引号内的设备占位符替换为所选模拟器的 UDID。

```zsh
xcrun simctl list devices booted
SIM_ID='YOUR_SIMULATOR_UDID'
SAMPLE="$(Tools/practice --pages)"
Tools/loop configure --project "$SAMPLE/Voyage.xcworkspace" \
  --scheme Voyage --target Voyage --source-root Voyage --platform sim --device "$SIM_ID"
Tools/loop install
open .build/LoopLab.app
```

上面的命令会生成一份新练习工程。已生成过的练习也可以直接把 `SAMPLE` 设为其路径。进入「旅行指南」，点侧边铅笔按钮，圈选列表标题，填写要求并保存。打开「龙井村」，保存第二条。在「我的标注」中核对即将分享的完整截图，勾选发送。每批最多 8 条。用 `Tools/loop sync` 同步已发送的任务。未接入模型时可先体验标注和队列。

### 真机与专用 Codex 会话

1. 运行 `./启动真机工作台.command`。用 ⌘N 选择项目、Scheme、App Target、设备、源码目录和开发团队。先用 Xcode 验证团队可以为该 App 签名，必要时换成自己的 Bundle ID。确认覆盖目标后选择「安装开发副本」，解锁手机并等待启动确认。
2. 如需使用内置的只读页面入口，核对 [BrowseProfiles.json](../Tools/BrowseProfiles.json) 中的工程相对路径、Target 和 Bundle ID。练习副本的路径与主示例不同，未匹配配置时可能需要手动回到详情页。不要将提交、购买等动作配置为浏览入口。
3. 确认允许向模型提供相关截图和业务源码，再安装并登录支持 App Server 的 Codex CLI。运行 `Tools/connect-codex` 生成本仓库的 MCP 配置和技能文件，核对并信任当前项目后运行 `Tools/phone-agent activate`。它会发起自检回合并绑定专用线程，可能产生模型用量。
4. 运行 `Tools/phone-agent listen` 保持前台监听，按 Control-C 停止。也可以在真机工作台按 ⇧⌘P 选择「开启后台监听」，此方式要求能找到 `node` 和 `codex`，在当前登录期间有效。两种方式只启用一种。关闭工作台后，后台监听仍可能继续处理已发送的任务。
5. 发送修复后，Mac 按项显示进度，完成同批改动后合并构建安装。复拍时 App 可能重启。若提示人工定位，返回原页后确认保存复拍。逐条核对截图和实际代码差异，选择接受，或只退回需要继续修改的一项。验收决定本身不会创建 Git 提交。

默认工作台使用 `.loop/`，真机启动脚本、项目 MCP 和专用线程使用 `.loop/phone/`。切换工程或设备前先停止监听并等待当前任务完成。模型可能收到截图、备注、历史、部分源码与已启用的诊断信息。即使存在遮挡功能，也请在发送前清除真实用户数据。不要分享本地队列、签名文件、绝对路径配置或会话记录。

## English

### Local setup

Use full Xcode on an Apple silicon Mac running macOS 15.6 or later. Check `xcodebuild -version`, `xcrun --find swiftc` and `/usr/bin/python3 --version`. Run `Tools/build-mac` from the repository root. Keep the built app under `.build/` so it can find its companion tools.

Use an isolated test device running iOS 17 or later. Installation can replace an app with the same bundle ID. The practice projects have separate directories but reuse the sample bundle IDs. Use the workspace to include the bundled local Pod and Swift package.

Boot a dedicated iPhone simulator, then replace the placeholder in this example. The practice command prints the path of a new project matching the video.

```zsh
xcrun simctl list devices booted
SIM_ID='YOUR_SIMULATOR_UDID'
SAMPLE="$(Tools/practice --pages)"
Tools/loop configure --project "$SAMPLE/Voyage.xcworkspace" \
  --scheme Voyage --target Voyage --source-root Voyage --platform sim --device "$SIM_ID"
Tools/loop install
open .build/LoopLab.app
```

Open the travel guide (旅行指南), tap the pencil, mark the heading and save a note. Open Longjing Village (龙井村) and repeat. Open the inbox (我的标注), check the full screenshots, select both drafts and send. A batch can contain up to eight items. Run `Tools/loop sync` to sync submitted items. You can try the editor and queue without a model.

### Paired device and Codex

1. Run `./启动真机工作台.command`. Press ⌘N to select your workspace, scheme, app target, device, editable source folder and development team. Verify signing in Xcode. Use your own bundle ID if necessary. Confirm the installation target, click 安装开发副本 and wait for the launch receipt.
2. Built-in routes match the workspace path, target and bundle ID in [BrowseProfiles.json](../Tools/BrowseProfiles.json). A new practice directory may need manual navigation. Only enable read-only routes.
3. If the data can be shared with a model, sign in to an App Server capable Codex CLI. Run `Tools/connect-codex` to generate project-local MCP and skill files. Review and trust the project, then run `Tools/phone-agent activate` to verify and bind a dedicated thread. The verification turn can use account credits.
4. Run `Tools/phone-agent listen` in a terminal and stop it with Control-C. Alternatively press ⇧⌘P in the phone workbench and choose 开启后台监听. This login-session listener needs both `node` and `codex` on the executable path. It can continue after the window closes. Run one listener at a time.
5. Send the fixes and follow progress. The Mac builds the batch and installs the update. Recapture may relaunch the app or ask you to return to a screen. Compare each result and inspect the source diff before accepting. Return only the item that needs another revision. Review decisions do not create Git commits.

The regular workbench uses `.loop/`. The phone launcher, project MCP and dedicated session use `.loop/phone/`. Stop the listener and let active tasks finish before switching. Screenshots, notes, history, source excerpts and enabled diagnostics may reach a model provider. Use synthetic data. Keep local queues, signing assets, machine settings and transcripts private.

## 排障与恢复 / Recovery

在当前工作台的目录下执行 `Tools/loop diagnostics`，真机工作台用 `LOOPLAB_DATA="$PWD/.loop/phone" Tools/loop diagnostics`。只读摘要按阶段显示最近 64 条耗时和结果。源码只写回一部分时，先[核对进度与人工修改](write-recovery.md)。启动回执超时时，先打开对应 App 并同步。详见[状态与恢复示例](reliability.md)。

Run the diagnostic command for the same workbench that launched the build. After a launch timeout, open the matching app and sync before retrying. Check local edits and saved progress before resuming interrupted file writes.

## Checks

参见[分层回归与运行环境](ci.md)和[五万创建点压力实验](build-index.md)。在仓库根目录运行。以下检查不会安装 App 或调用模型。集成检查需要完整 Xcode，混编规模测试另需 Ruby 和 `xcodeproj`。

Run from the repository root. These checks do not install an app or invoke a model. Integration checks require full Xcode. The mixed-language stress test also needs Ruby with the `xcodeproj` gem.

```zsh
/usr/bin/python3 -B -Werror -m unittest discover -s Tests
Tools/mcp-call quare_settings '{}'
/usr/bin/python3 -B Tests/verify_batch_ui.py
/usr/bin/python3 -B Tests/verify_guide.py
/usr/bin/python3 -B Tests/verify_protocol.py
/usr/bin/python3 -B Tests/verify_sites.py
/usr/bin/python3 -B Tests/verify_build_index.py
/usr/bin/python3 -B Tests/verify_store.py
/usr/bin/python3 -B Tests/verify_viewport.py --build-only
/usr/bin/python3 -B Tests/verify_targets.py
/usr/bin/python3 -B Tests/verify_incremental.py
/usr/bin/python3 -B Tests/verify_mixed_build.py
```

上面的 `--build-only` 仅用于本地编译和签名检查。要运行与 CI 相同的 UIKit 测试，请按[模拟器复现步骤](ci.md#在本地复现)准备 libclang 和 iOS 17 或更高版本运行时。`Tests/run_simulator.py` 会新建临时 iPhone，运行 66 项视口检查，再用两次安装验证 OC 和 Swift 创建定位与手动复拍，最后清理临时设备。无需指定或启动已有模拟器。

To run the UIKit checks from CI, follow the [local setup](ci.md#在本地复现). `Tests/run_simulator.py` creates a temporary iPhone simulator, runs 66 viewport checks, tests creation anchors and recapture across two installations, then removes the device. The optional `--build-only` command above only builds and signs the viewport app.

| 现象 / Symptom | 排查方式 / Check |
| --- | --- |
| 找不到目标 / Target missing | 选择工作区和共享 Scheme，多目标时指定 App Target。Use the workspace and a shared scheme, then select the app target explicitly. |
| 队列为空 / Empty inbox | 核对设备、工作台和发送状态。Verify the device, the workbench data directory and whether drafts were sent. |
| 复拍等待 / Capture pending | 手动回原页核对。目标已删除时可放弃本轮复拍，记为未验证。Return to the screen or end an impossible capture as unverified. |
| 自动处理未启动 / No automatic pickup | 检查安装回执、项目 MCP 信任和专用线程。Check the launch receipt, project trust and dedicated thread. |

`Tools/test-plain` 和 `Tools/test-voyage` 会安装测试 App，仅传入专用模拟器的 UDID。`Tests/verify_market.py` 需要使用者自行生成的四页真机批次记录。仓库不含真机回执。

`Tools/test-plain` and `Tools/test-voyage` install apps and require a dedicated simulator UDID. `Tests/verify_market.py` audits a four-page batch you create on a paired phone. No personal device receipts are distributed.
