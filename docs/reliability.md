# 从一条标注追踪构建、安装与验收

[八章教程](learn/README.md) · [多文件写回](write-recovery.md) · [单文件解析与分片索引](build-index.md) · [分层回归](ci.md)

假设在 Market 同时圈选价格 A 和运费 B。价格改成蓝色，运费整行删除。二者可以共享一次安装。回到商品页面后，A 能拍到修改后的价格，B 已经消失。此时要分开回答三个问题。

1. 代码是否写全了？检查本次交付的差异、授权文件集合和写回计划。
2. 设备是否运行了这次构建？核对设备、应用和本轮安装 UUID 的启动回执。
3. 每一项能否验收？A 有本轮复拍图可供对照。B 失去了复拍目标，需要用户主动结束等待，保留未验证记录。

## 先读状态，再读截图

[Shared/Wire.swift](../Shared/Wire.swift) 中的 `LLTicketStage` 供 Mac 和 iOS 共用。[ticket_protocol.py](../Tools/ticket_protocol.py) 是 Python 端的判定入口。跨语言的持久状态保持为字符串。两端通过[真实编解码测试](../Tests/verify_protocol.py)交换新旧票据，同时比较状态集合和统计结果。

| 条目状态 | 说明 | 可以做什么 |
| --- | --- | --- |
| `draft`、`sent` | 草稿、已发送 | 已出现在手机整组清单里的草稿先等附件到齐 |
| `working`、`stopping`、`building` | 执行、停止中、构建安装中 | 先确定批次所有者，进程中断后核对已有进度 |
| `waiting` | 已收到安装回执，尚缺有效复拍 | 返回原页，必要时手动核对。确实无法复拍时可结束本轮 |
| `review`、`answered` | 已有复拍结果，或已收到提问答复 | 用户可逐条接受或退回 |
| `failed` | 某一步失败 | 检查源码差异和故障阶段，再选择对应重试入口 |
| `accepted`、`unverified`、`withdrawn`、`stopped` | 本次处理已结束 | 只把 `accepted` 计为已接受。后续可用操作依状态而定 |

`waiting` 可以跨进程存在。Mac 退出不会使一张已经安装、还在等图的票据变成需要重编译的任务。手机上的 `accepting`、`abandoning` 等表示本机已保存决定，等 Mac 确认。MCP 的 `closed` 表示批次交付结束，条目的验收仍各自进行。

**同一行源码可以创建很多个实例。** 新元素一起传递 `framework`、`identityKind`、`ambiguous` 三个字段。框架为 `uikit` 或 `swiftui`，身份来源为业务标识、推断结构、创建锚点或无标识，对应 `business`、`inferred`、`creation`、`none`。三项全缺时按旧版角色文字兼容，缺一部分则拒收。业务 ID 即便形似创建键也保持业务身份。重复业务 ID 即使没有 `site` 也可能有歧义。不要用变量名、文案或屏幕坐标猜测是哪一条商品。

[采集端](../Overlay/Capture.swift)发现主元素重复时仍允许提问，修复需重圈唯一目标。旧客户端已经提交的歧义修复在新版安装后记作 `unverified`，不会进入换页计划。唯一创建锚点跨安装时仍需手动核对和双版本映射证明。升级时请同时更新工作台和被测开发副本。

## 丢了哪一步，怎样继续

| 现象 | 先检查什么 | 下一步 |
| --- | --- | --- |
| 手机发了两条，Mac 只收到一条 | 发送清单和两组票据、截图是否都到齐 | 保留 `pendingSubmission`，继续同步。期间禁止单发、归档或删除已被该组占用的草稿 |
| 两个文件只写入一个 | 授权范围、原文、目标版本和当前内容 | 对照[写回恢复步骤](write-recovery.md)显式重试。发现外部编辑先保留现场 |
| 编译过程中又保存了业务代码 | 构建前后源码清单的摘要 | 本次修复安装会停止，核对修改后重新构建 |
| 设备迟迟没有回执 | 解锁手机，打开对应 App，核对当前工程和设备 | 同步可补登记已成功的启动。不要直接反复覆盖安装 |
| 同屏多项复拍只有部分成功 | [Store](../Overlay/Store.swift) 逐项记录错误，已成功的结果仍会发布 | 修复空间或写入问题，重新进入页面，补拍失败项并同步 |
| 原控件已经删除 | 检查本轮的代码改动、安装号和页面 | 手机或 Mac 选择「放弃本轮复拍」并确认。保留修改和历史，如需继续就重新圈选 |

为什么迟到的回执有时有效？[安装器](../Tools/target.py)启动前，先让队列保存 `pendingInstall`，其中有安装号、批次、成员轮次和业务源码摘要。[恢复逻辑](../Tools/install_recovery.py)将它与当前设备、安装尝试、已安装记录和独立回执逐一核对。MCP 隔离模式还要检查编辑副本。匹配时才补填轮次的 `installID`，无需再安装一次。新构建开始会先作废旧的待确认记录，避免把上一版迟到的回执算到新版本上。恢复只补登记，不重放先前的页面跳转。

终端也可以结束指定等待。先核对 `Tools/loop snapshot` 中同一条目的标注 ID、最新轮次号和该轮的安装 UUID，命令格式为 `Tools/loop abandon <标注UUID> <轮次号> <本轮安装UUID>`。请勿使用圈选原图时的旧安装号。Mac 离线时可先记入本地队列，重新同步后手机才能看到最终结果。该命令会修改任务状态，无法替代接受或回滚。已进入验收、换轮或换包后，旧决定都会失效。

## 用一份只读摘要定位延迟

普通工作台和真机工作台各有自己的选中工程。以下两条命令分别查看对应目录，均不会连接设备、调用模型、构造队列或触发重试。

```sh
Tools/loop diagnostics
LOOPLAB_DATA="$PWD/.loop/phone" Tools/loop diagnostics
```

[operation_log.py](../Tools/operation_log.py) 在当前工程和设备对应的本地目录保存 `operations.json`。命令输出版本 1 的 `events` 数组，按阶段结束顺序列出最近 64 条。记录里的 `at` 是结束时的 Unix 秒，`elapsedMS` 用单调时钟计算，调整系统时间不影响耗时。可按 `build` 或 `batch` 关联各步，缺少相应 UUID 时该字段为空。

- `writeback` 对应副本写回。直接编辑原目录时没有这一阶段。
- `build` 包含映射 `mapping` 和 Xcode 构建 `xcodebuild` 等子阶段。三者有重叠，不能相加。比较两次映射耗时时，请同时检查[语法缓存的失效条件](build-index.md)。
- `launch` 表示执行安装启动，`receipt` 表示等候新进程的回执。若后者失败，随后同一安装出现 `recover` 成功，表示已经补登记。
- `transfer` 只记录同步拉取或核对启动身份失败的情况，以免空闲轮询占满记录。

`result` 的取值为 `ok`、`io`、`invalid`、`interrupted`、`failed`。它们是粗粒度的分类，具体错误仍需结合工作台提示。摘要不写入异常原文、源码、路径、标注内容或截图。文件损坏、超限或无法写入时优先让业务操作继续。记录缺失不能作为操作成功或失败的证据。此摘要与可选的业务事件采集、完整编译日志是独立的。

## 复现实验

在仓库根目录运行以下命令。第一组走真实磁盘队列与终端入口，用替身模拟设备、编译与模型。第二组需要 Swift，验证协议往返、部分复拍写入失败和重试。

```sh
python3 -B -Werror -m unittest Tests.test_diagnostics Tests.test_recovery Tests.test_write_recovery
python3 -B Tests/verify_protocol.py
python3 -B Tests/verify_store.py
```

从 `test_late_boot_on_sync` 开始，先看初次启动超时产生的 `receipt` 失败，再看同步得到的 `recover` 成功。对照 `test_second_compile_failure_cannot_accept_late_first_build`，观察为什么第二次编译失败后即使手动恢复了旧源码，也不能再接受第一次启动的回执。
