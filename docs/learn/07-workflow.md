# 第 7 章　AI 自动修改闭环

[课程目录](README.md) · [上一章](06-identity.md) · [下一章](08-device.md)

在 Voyage 同时发出两条标注。A 要把列表里的「杭州漫游」改成「杭州漫步」，B 要把龙井村详情里的「散步笔记」改成「漫步手记」。第一轮装好，A 通过，B 退回一句「保留文案，标题改成蓝色」。两处代码偏偏都在 `JournalView.swift`。为什么下一次只处理 B？如果中途断线，会再调一次模型、再装一次包吗？

这里沿用[原始演示](../articles/how-looplab-works.md)的文案。[教学样本的 B](../../Tests/Fixtures/Pages/JournalView.swift#L481-L487)仍是「散步笔记」。当前 Voyage 的 [A](../../Voyage/Voyage/JournalView.swift#L374-L380) 和 [B](../../Voyage/Voyage/JournalView.swift#L480-L491) 可以对照阅读，B 已是蓝色「漫游札记」。读代码时把三个动作分开追踪，分别是**谁领取了工作、哪些源码确实变了、用户接受了哪一轮**。

## 1. 一次发送为何需要好几个编号

模型上下文协议（MCP）让客户端发现工具、按参数调用工具并读回结构化结果。LoopLab 的 Mac 进程提供工具，Agent 读取标注、推理和编辑，Mac 再检查差异、构建和安装。下面画的是 MCP 路径上两条修复都成功的情形。

```mermaid
flowchart TD
    S["手机一次发送 A、B"] --> Q["Mac 冻结批次 A1、B1"]
    Q --> W["会话领取并编辑"]
    W --> R["按条答复，最后一条复核差异"]
    R --> I["共用一次安装"]
    I --> A["A 复拍后接受"]
    I --> B["B 复拍后退回"]
    B --> N["新批次只有 B2"]
    N --> Z["再次编辑、安装并复拍 B"]
```

| 标识 | 回答的问题 | 例子 |
| --- | --- | --- |
| `ticket.id` | 哪张原始标注 | B 第二轮仍用 B 的截图和历史 |
| `submission` | 手机哪一次按下发送 | A、B 来自同一张清单 |
| `send_id` | Mac 这一次把哪些任务交给会话 | 首批 A、B，次批只有 B |
| `revision` / `rounds[].number` | 这条标注的第几轮 | A 停在 1，B 进入 2 |
| `request_id` | 这次答复是否已受理 | B2 的答复重试沿用同一请求号 |
| `installID` | 画面由哪次安装产生 | 原票据记录旧包，本轮答复另记新包 |

先读 [submission_ids](../../Tools/workflow.py#L146-L159) 和 [Queue._admit_submissions](../../Tools/workflow.py#L342-L371)。手机的 `*.send.json` 要与文件名对应，只接受 1 至 8 个互不重复的标注 UUID。Mac [同步草稿](../../Tools/workflow.py#L383-L415)时检查票据、安装回执和三张图片。即使拿到了清单和 A，只要 B 的裁图还在传，`drafts.issuperset(ids)` 就为假。等整组有效且无人归档，才一起从 `draft` 到 `sent`。旧版单张票据还有 `ticket.sent` 的兼容入口。

先停在 B 的截图未传完的时刻。假如 Mac 把 A 单独发送了，下一次收到 B 时，A 已经离开草稿集合，整组就再也凑不齐。现在已到的 A 带有 `pendingSubmission`，保留其所属清单。Mac 单发和 MCP 发送草稿都要等附件齐全。下一次同步会重算这一标记，清单生效后，A、B 才获得相同的 `submission`。可以在 [test_partial_submission_cannot_be_split_by_mac_or_mcp](../../Tests/test_recovery.py) 看到一张被截断的 PNG 怎样触发这个分支。

[分组与分配](../../Tools/sends.py#L30-L87)先从待处理项中选创建时间最早的一组，再把下一轮编号固定下来。以下节选自 `allocate`。

```python
ids = next_group(q, ids)
batch = dict(id=identifier(), state="queued", owner="", created=time.time(),
             revisions={uid: len(q.rows[uid]["report"]["rounds"]) + 1 for uid in ids},
             done={}, steps=[], requests={}, step="已发送，等待会话领取")
q.mcp.setdefault("batches", {})[batch["id"]] = batch
q.mcp["active"] = batch["id"]
```

`revisions` 的键就是成员表。编辑期间到达的 C 不会改变这一批还差几份答复。新清单按发送分组，带 `returnedAt` 的退回项按原清单和已完成轮数分组。已有历史却缺少退回时间的清单成员单独处理。全部来自旧版、没有清单时，仍允许一起处理。[自动唤醒](../../Tools/sends.py#L100-L121)还为同清单同轮未决定的条目留出最多 35 秒，给用户时间逐条操作。

## 2. 谁启动 Agent，谁能领取

从不同入口看到的调用栈不同。排查时先找实际走的那一条。

| 入口 | 谁发起处理 | 怎样交付 |
| --- | --- | --- |
| 专用 Codex 线程 | 本机监听进程通过 App Server 启动回合 | 专用 MCP 工具领取指定批次、上报进度、逐条答复 |
| 普通 MCP 会话 | 已连接的客户端调用工具，旧的自动唤醒路径可用 [codex queue 通知绑定会话](../../Tools/sends.py#L122-L132) | 同样经过领取、归属校验和 `resolve` |
| 独立运行 | [Queue.run](../../Tools/workflow.py#L510-L553) 调用 [agent.resolve](../../Tools/agent.py#L111-L170) | 一批一个临时目录和 `codex exec`，统一校验 JSON 答案 |

专用线程有一个容易忽视的故障窗口。Mac 已发出启动请求，收到响应前进程退出。单看超时，无法区分请求丢失和模型已经在工作。读 [tick 与 reserve](../../Tools/native_agent.py#L86-L144)，在锁内核对项目和轮次，先给批次写入 `nativeAttempt` 并持久化。随后才有 [App Server 的 turn/start](../../Tools/native_rpc.py#L189-L218)。重启后能看到尝试记录就不盲目再投递。`reset_unclaimed` 还要求事件能证实领取失败，且无领取者、基线或答复。

专用线程能用的[五个工具](../../Tools/mcp_stdio.py#L29-L46)分别是 `quare_status`、`quare_inbox_next`、`quare_inbox_show`、`quare_inbox_progress`、`quare_inbox_resolve`。其中 `next` 要求 `send_id`，工具参数里去掉了自行接管和手填身份等选项。[take 与 check_owner](../../Tools/sends.py#L193-L268)再核对实际会话。重领时跳过 `done` 中已答复的成员，保留原始基线。

独立入口遇到已绑定或活动的 MCP 批次会拒绝接手。它把允许访问的源码复制到临时目录，纯提问用只读沙盒，有修复项才用可写沙盒。[validate_answers](../../Tools/agent.py#L44-L66)核对答案与标注一一对应，禁止提问声明修复。读两条路径的日志时，别在独立入口寻找 MCP 的 `request_id`。

## 3. 如何判断 Agent 确实改了代码

先跟着 B 的第二轮走一遍。客户端用 `quare_inbox_next` 领取工作，拿到编辑目录、B 的 `id` 和本轮 `revision`。通过 `quare_inbox_show` 查看图片与历史，再用 `quare_inbox_progress` 指明准备编辑的文件。下面按[工具参数定义](../../Tools/mcp_schema.py#L50-L63)写出最后一步 `quare_inbox_resolve` 的参数示意。示例用短名称代替真实编号，假定该文件就在编辑目录下。

```json
{
  "id": "B",
  "send_id": "batch-2",
  "revision": 2,
  "request_id": "B-2",
  "as": "fixed",
  "files": ["JournalView.swift"],
  "note": "保留漫步手记，只把标题改成蓝色。请在龙井村核对正文颜色。"
}
```

[progress](../../Tools/sends.py#L271-L300) 要求这些文件使用基线中的相对路径。答复写入时，[证据标记](../../Tools/sends.py#L477-L487)取本条进度里报告过的文件与实际变化文件的交集，非空才记为 `verified`。这个字段只能把进度和差异联系起来。如何知道某个文件真的变过？

首次领取时，[take](../../Tools/sends.py#L199-L224) 将原文保存在项目数据目录的 `sends/<批次>/before/`，把每个相对路径的 SHA-256 摘要放进 `baseline`。随后 [changes](../../Tools/sends.py#L303-L324) 对照文件集合，拒绝集合变化，按内容摘要找出改动文件，用原文和现文生成 `changes.diff`。即使修改时间相同，内容变化仍然可见。

如果编辑目录和工程源码目录不同，[apply_workspace](../../Tools/sends.py#L327-L352) 会检查两边。原件必须仍是基线或上次写回版本，副本必须仍是核对答复时的版本。有人在 Xcode 改了原件，或 Agent 在答复后又改了副本，都会停止写回。直接编辑路径跳过这一步。[apply_edits](../../Tools/agent.py#L69-L95) 委托 [writeback](../../Tools/writeback.py#L39-L127) 保存备份和差异，每个文件替换前再读一次原件。单个文件的原子替换保障读者只能看到整个旧文件或新文件，不能保证多个文件同时更新。

**如果写入第二个文件时磁盘已满，怎么继续？** 先看 [writeback.prepare 和 resume](../../Tools/writeback.py)。写回前把原件、目标文件与差异备份到工程外，最后写入 `plan.json`。每完成一项更新 `progress.json`。重试时逐一核对现场。已经写好的第一项应与目标版本一致，尚未处理的第二项应保留原始内容。若替换刚完成、进度尚未保存，下一项也可能已经是目标版本。如果此时开发者手动改成了第三个版本，必须停下来让人核对。具体恢复入口见[多文件写回指南](../write-recovery.md)。

[resolve](../../Tools/sends.py#L444-L501) 在同一所有者和批次下查 `requests`。相同请求号、相同归一化参数会返回 `replay=True`，免去再追加一轮。相同号却改了答复内容会被拒绝。第二轮起必须提供 `send_id` 或 `revision`。最后一条即使是提问，也要再运行 [verify_final](../../Tools/sends.py#L504-L510)。

```python
fixed = [a for a in replies if a["as"] == "fixed"]
if bool(modified) != bool(fixed) or any(file not in modified for a in fixed for file in a.get("files", [])):
    raise Refused("invalidEvidence", "最终源码与本批答复不一致，请核对是否撤销了修复", True)
```

前半句比较「是否有实际修改」与「是否有修复答复」。后半句要求修复中列出的文件仍然有差异。试想 B 的编辑把 A 改回了原文，文件里仍有 B 的变化。两份答复列的都是 `JournalView.swift`，这道检查仍可通过。它能检出文件级矛盾，无法判定每处业务效果，后面还需要逐页复拍。

## 4. 批次关闭后，为什么还能退回一条

[deliver 和 finish](../../Tools/sends.py#L355-L425) 只把 `fixed` 项交给 [Queue.install](../../Tools/workflow.py#L475-L508)。纯答疑批次以 `notRequired` 结束。有修复时共用一次构建安装，启动成功就把版本号写进各自最新一轮，先保存再同步。此时可能同时看到批次 `closed`、A 已 `review`、B 还在 `waiting`。三个状态分别描述交付完成、A 已有可比画面、B 仍缺复拍。

### 同一批可以有两个不同的结局

假设 A 已验收，B 所在的控件在改版后消失。B 无法复拍时，可以在手机或 Mac 明确选择「放弃本轮复拍」。[abandon](../../Tools/ticket_protocol.py) 校验当前状态、轮号、修复结果和安装号。只有这一条从 `waiting` 进入 `unverified`，保留答复、代码和历史，不会生成复拍证明。此时 [LLBatchProgress](../../Shared/Wire.swift) 应当显示已接受 1/2、未验证 1。想继续检查 B，可以对当前画面重新圈选。

如果旧客户端提交的是重复主元素，安装回执到达时，[attach](../../Tools/install_recovery.py) 会把已经修复但无法核实实例的那一项记为 `unverified`，同批其余可复拍项目继续等待。新客户端会在保存修复前要求重圈，提问仍然可用。

### 有了可比较的结果再做决定

[decide](../../Tools/workflow.py#L162-L177) 只对 `review` 或 `answered` 的最后一轮生效，核心分支如下。

```python
if action == "accept":
    report.update(state="accepted", message="已由用户验收")
elif action == "return" and valid_text(comment, 2000):
    item["pending"] = comment.strip()
    report.update(state="sent", message="已退回，等待 Codex 处理下一轮")
```

退回后 B 的首轮仍在 `rounds`，新意见放进 `pending`，下次答复才追加第二轮。A 已经 `accepted`，不会再次进入 `pending(q)`。注意同名的两处 `pending` 分别是条目里的意见和筛选待处理项的函数。

如果在普通 MCP 会话里发起验收，[review](../../Tools/controls.py#L17-L78) 还会让客户端先预览，再原样带回 `expected` 快照。接受和退回要经过[本机确认窗口](../../Tools/controls.py#L92-L119)。等待用户操作时会释放写锁，回来重新同步，假如手机已经作了决定，快照就会过期。这也解释了为什么专用线程的五个工具里没有验收。对已经接受的 A，用户仍可明确要求 `reopen`，保留上次决定并附加新要求。

**逐条退回与源码回滚要分开操作。** [撤销发送](../../Tools/recycle.py#L92-L116)可在领取前从队列里移走单项。[停止批次](../../Tools/recycle.py#L29-L40)不会自动还原已经写入的源码。如果真正需要撤销 B 的颜色，先比对 B 第二轮的 `before`、`changes.diff` 和当前源码，只逆向修改对应的颜色修饰符，复查 A 的标题和 B 的文案。整文件恢复可能抹掉后来他人的修改。若要撤销第一轮的 B，也要从同文件的两处差异中单独选出 B。

## 5. 离线实验，复现只退回 B

在仓库根目录用 macOS 或 Linux 的 Python 3.10+ 运行。这里用 A、B 简写内存中的键，跳过手机票据解析，直接调用真实决策、分批和差异检查函数。不会启动 Codex、改动源码或访问设备。

```bash
PYTHONPATH=Tools python3 -B - <<'PY'
from types import SimpleNamespace
import sends, workflow
from common import Problem

rows = {
    uid: dict(ticket=dict(created=index), submission="voyage",
              report=dict(state="review", rounds=[dict(number=1)]))
    for index, uid in enumerate("AB")
}
q = SimpleNamespace(rows=rows, mcp={})
workflow.decide(rows["A"], "accept", 1)
workflow.decide(rows["B"], "return", 1, "保留文案，标题改成蓝色")
print([r["report"]["state"] for r in rows.values()])
batch = sends.allocate(q, sends.pending(q))
print(batch["revisions"])
assert batch["revisions"] == {"B": 2}

try:
    workflow.decide(rows["B"], "accept", 1)
except Problem as error:
    print(error)
else:
    raise AssertionError("错误地接受了旧决定")

reply = {"files": ["JournalView.swift"], "as": "fixed"}
try:
    sends.verify_final([], [reply])
except sends.Refused as error:
    print(error.code)
else:
    raise AssertionError("缺少实际差异")
PY
```

预期输出如下。

```text
['accepted', 'sent']
{'B': 2}
当前条目或轮次已经变化，请刷新后再验收
invalidEvidence
```

第三行发生在 B 仍是 `sent` 时。即使轮号还是 1，状态已经不允许接受。把 `rows["B"]["report"]` 换成 `dict(state="review", rounds=[dict(number=1), dict(number=2)])` 再用轮号 1 验收，也会触发同一错误，这次是轮号过期。最后一行故意给出空差异。若在真实工作中看到它，先对照领取时的编辑目录和保存的差异，再检查是否把其他文件写进了答复。

继续读[半批断线后只处理剩余成员的测试](../../Tests/test_sessions.py#L229-L252)和[启动响应丢失测试](../../Tests/test_native_agent.py#L136-L143)，比较「重读已保存结果」和「重新执行一次外部操作」的代价。

## 6. 故障实验，验证重试的范围

在仓库根目录执行。测试目录模拟附件传输中断、写回故障和回执延迟，模型及安装均由替身提供。

```sh
python3 -B -m unittest discover -s Tests -p test_write_recovery.py -v
python3 -B -m unittest discover -s Tests -p test_recovery.py -v
```

预期两组测试都显示 `OK`。重点查看 [test_cli_retry_resumes_without_reinvoking_model](../../Tests/test_write_recovery.py) 对模型调用次数的检查。再看 [test_late_boot_before_retry_does_not_reinstall](../../Tests/test_recovery.py) 为什么还要检查编译和启动次数。前者防止再次生成修改，后者防止覆盖已经装好的版本。

## 思考题

**安装命令中断，应该再让 Agent 修改一遍吗？** 先查看 [recover_install](../../Tools/sends.py#L375-L402)。若修复项的安装号一致，且持久回执的版本、设备和应用对应，可以补登记。证据不足则保留修改和答复，进入 `buildFailed` 供显式重试。独立入口也有[保留答复、只重试安装](../../Tools/workflow.py#L513-L544)的分支。

**为什么 A 已接受仍值得回看？** A 和 B 同属一个源文件，还可能共用样式或容器。队列保证 A 没被重新派发，后续代码仍可能影响 A。下一章沿着手机传回的证据，追踪怎样认出正确的新包和页面。

[下一章 · 真机通信与验收](08-device.md)
