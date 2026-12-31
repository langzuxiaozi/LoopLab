# 第 8 章　真机通信与验收

[课程目录](README.md) · [上一章](07-workflow.md)

接着第 7 章的两条标注，A 是列表标题，B 是龙井村详情标题。Voyage 的新包已经装好，Mac 也拿到了龙井村的截图。它可能来自昨天的安装，也可能是今天第一轮的截图。更棘手的是，孤山和龙井村共用同一个详情视图。怎样确定眼前这张图确实属于 B 的第二轮？

顺着一张图往回查，依次需要认出**安装实例、页面、目标、标注轮次**。这四层证据只决定能否把图交给用户对比。「保留文案，标题改成蓝色」有没有达到预期，仍由用户判断。

```mermaid
flowchart TD
    A["Mac 写入安装尝试"] --> B["手机启动并发布回执"]
    B --> C["Mac 确认安装并下发报告"]
    C --> D["手机恢复页面，核对当前帧"]
    D --> E["手机写入复拍证明和 PNG"]
    E --> F{"Mac 核对版本、轮次和位置"}
    F -->|缺少证据| G["保持等待，检查原页面"]
    F -->|通过| H["展示对比，由用户接受或退回"]
    G -->|本人确认放弃本轮| I["保留修改，记为未验证"]
```

## 1. 以 App 沙盒为界，分清谁在写

iOS 为每个应用分配数据容器，应用用系统 API 找到自己的 Application Support 目录。[LoopStore.prepare](../../Overlay/Store.swift#L110-L133) 在里面创建 `LoopLab/v1`，设为排除备份，写入 `out/ready.txt`。这些文件位于数据容器，和已经签名的 `.app` 内容分开。覆盖安装时可能保留旧数据，因此「磁盘上存在一张图」不足以说明它属于新包。

下表路径相对于 `Library/Application Support/LoopLab/v1/`。`u` 代表标注 UUID，`s` 代表发送清单 UUID，`n` 代表轮次。

| 文件 | 产生方 | 消费方从中得到什么 |
| --- | --- | --- |
| `out/ready.txt` | 手机 | 本次启动加载的 `LoopBuild.id` |
| `out/u.json`、`out/u.png`、`out/u.base.png`、`out/u.crop.png` | 手机 | 票据、带标记全图、无标记底图、选区裁图 |
| `out/s.send.json` | 手机 | 用户这一次发送了哪几条 |
| `sync.json` | 启用相应编译条件的手机组件 | 构建号、产物摘要、`out` 文件的大小和摘要 |
| `in/u.json` | Mac | 状态、答复历史、待复拍的安装号和轮次 |
| `out/u.n.match.json`、`out/u.n.after.png` | 手机 | 当前帧的位置证明和复拍图 |
| `out/u.n.decision.json` | 手机 | 对指定轮次的接受或退回决定 |

[LoopStore.save](../../Overlay/Store.swift#L251-L312) 在同一个 actor 中把三张图分别原子写入，最后写票据 JSON。某次写入出错，就清理本次 UUID 下已写的附件。若票据已有、发送清单写失败，会返回 `sendFailed`，原草稿仍可重发。理解这一点就能区分「图片完整」「用户决定发送」「传输目录已经更新」这三件事。

Mac 侧 [Target](../../Tools/target.py#L125-L169) 根据设备类型选择传输方式。模拟器通过 `simctl get_app_container` 获得本地路径并检查容器边界。真机通过 Xcode 的 `devicectl device copy`，用设备编号选择手机，用 `appDataContainer` 和 Bundle ID 指定应用数据域。`from` 是取回手机文件，`to` 是向手机发送报告。Mac 在当前目标的数据目录下用 `captures/` 保存拉回的文件。

## 2. 从安装请求到新包回执

[Target.install](../../Tools/target.py#L278-L332) 生成新的构建 UUID，交给组件编译流程，并在启动前把 UUID、设备和 Bundle ID 写进 `attempt.json`。这条记录只表示尝试过。首次启动可能还要解锁设备、确认开发签名，Mac 需要等手机返回对应编号。

真机上，工程登记存在且不属于 `sourceOnly` 时，还要比对[签名后产物摘要](../../Tools/transfer.py#L20-L35)。Xcode 可能把业务代码放进 `.debug.dylib`，仅比较启动壳容易漏掉业务变化。因此 Mac 读取主程序、存在时的调试动态库和 `_CodeSignature/CodeResources`。手机端的 [LoopTransfer.publish](../../Overlay/Transfer.swift#L36-L70) 也读取自身产物，再枚举 `out` 普通文件。下面节选了发布的最后四行。

```swift
let payload = Manifest(build: LoopBuild.id, identity: identity, files: next.mapValues { $0.2 })
try JSONEncoder().encode(payload).write(to: root.appendingPathComponent("sync.json"), options: .atomic)
cache = next
pending = false
```

`files` 中每项包含字节数和 SHA-256。手机按 256 KiB 分块读文件，按修改时间和大小复用已有结果。先准备清单再原子替换，避免 Mac 读到半份 JSON。若读取清单后某个附件恰好又被更新，Mac 仍要检查收到的内容。

[transfer.pull](../../Tools/transfer.py#L57-L111) 先取清单，校验构建号、产物身份、文件名和大小上限。已有同长度文件时，先查 `transfer.json` 中的摘要和本地文件元数据，必要时重算摘要。其余文件下载到临时目录，检查大小、摘要、JSON 编码或 PNG 结束标志。全部检查完成后才依次写入，启动回执和发送清单排到最后。队列等 `pull` 成功才读，这样下载中断就不会抢先领取半组。

[confirm_boot](../../Tools/target.py#L198-L219) 把 `ready.txt` 与本次尝试对照，检查设备与应用。有产物身份时还要核对传输记录。通过后才把本次尝试保存为 `installed.json` 和记入 `receipts/<构建号>.json`。模拟器与未带产物身份的兼容路径走[目录读取和格式检查](../../Tools/target.py#L165-L196)，不能假设它们也做了逐文件摘要比对。

反向的 [Target.push](../../Tools/target.py#L221-L246) 用 `sent.json` 比较报告。带产物身份的真机只复制变化项，成功后再更新发送记录。中途断线，下次可重发同名状态快照。第 7 章里已经保存的答复仍是同一轮。

### 启动回执迟到时，任务还能继续吗？

想象手机首次打开新包前需要确认签名，Mac 已经等到超时。此时有两个独立问题。设备后来究竟启动了哪个包？它是否仍对应等待中的那批代码？

1. [remember](../../Tools/install_recovery.py) 在启动前把构建号、批次、各条轮次和源码清单摘要写入队列的 `pendingInstall`。这只记录一次尝试。
2. 用户打开新包后再次同步，或明确重试前，[reconcile](../../Tools/install_recovery.py) 核对当前尝试、设备回执和历史回执，再检查批次、修复项集合、轮次及源码摘要。隔离编辑时还要核对副本。
3. 全部一致才把安装号补入本轮，恢复待复拍项目。不会自动重放先前的页面切换，用户可能已经在浏览别处。如果超时后有人修改了源文件，迟到的包就不能代表最新代码。

对照[恢复测试](../../Tests/test_recovery.py)中的 `test_late_boot_on_sync` 和 `test_late_boot_after_source_changed_does_not_close_failure`。两次都收到了真实格式的启动凭证，为什么只有前一个能恢复？

## 3. 装一次包，怎样回到两个页面

[捕获代码](../../Overlay/Capture.swift#L374-L385) 优先读取已配置的业务浏览地址 `browse`。拿不到地址才观察 UIKit 的 `viewport`。这两条路径解决的问题不同。

### Voyage 知道「龙井村」是谁

[GuideVisit.address 和 decode](../../Voyage/Voyage/JournalView.swift#L273-L316) 把版本、排序、列表顶部地点、详情地点和可选弹层编码在一个字符串里。假设顶部正好是龙井村，`v1.walk.longjing` 表示列表，`v1.walk.longjing.longjing` 表示从该位置进入龙井村详情。两个 `longjing` 各有用途，详情地点也可以与顶部地点不同。

Mac 通过[工程登记或示例配置](../../Tools/instrument.py#L16-L42)得到允许的启动参数名。[Voyage 配置](../../Tools/BrowseProfiles.json#L1-L8)把 `VoyageBrowseV1` 和 `voyage-browse` 对应起来。App 在 [restore](../../Voyage/Voyage/JournalView.swift#L318-L336) 中优先解析显式启动参数，重复参数或无效地点会回首页。没有显式参数才读取保存的位置。这里没有录制一串点击，排序和详情都能直接从数据恢复。

[pages.plan](../../Tools/pages.py#L98-L132) 按标注创建时间排序，相同地址合并成一页。首个地址随安装启动，计划单独保存在 `visits/<构建号>.json`。待这一页所有目标都有证明，[advance](../../Tools/pages.py#L135-L196) 才允许 [reopen](../../Tools/target.py#L255-L276) 在同一个包上重启进程。启动前会先记录 `requestedAt`，防止一次命令失联后反复终止 App。

**实验一**　在仓库根目录用 macOS 或 Linux 的 Python 3.10+ 运行。给 B 再添一个同页标注，故意按 B、A、B 的顺序传入，只做计划和参数生成。

```bash
PYTHONPATH=Tools python3 -B - <<'PY'
from common import ROOT, identifier
from instrument import resume_argument
from pages import plan

config = dict(container=str(ROOT / "Voyage/Voyage.xcworkspace"),
              target="Voyage", bundle="dev.looplab.sample.voyage")
a = "v1.walk.longjing"
b = a + ".longjing"
items = [dict(ticket=dict(id=identifier(), browse=address, created=order))
         for order, address in [(2, b), (1, a), (3, b)]]
visits = plan(config, items)
for page in visits:
    print(resume_argument(config, page["browse"]), len(page["ids"]))
assert [v["browse"] for v in visits] == [a, b]
PY
```

应看到 `voyage-browse=v1.walk.longjing 1` 和 `voyage-browse=v1.walk.longjing.longjing 2`。把配置里的 Target 改错，计划会变空、断言失败。即使手机带回格式正确的地址，Mac 也要找到对应的工程配置才能使用。这个练习不会启动 App。

### 通用 UIKit 能观察到什么

未使用业务路由时，Mac 只传 `looplab-viewport=<标注 UUID>`，由 App 查本地票据。[LoopPosition.observe](../../Overlay/Viewport.swift#L173-L209) 记录可确定的页签、滚动区域、偏移和范围。能唯一认出首个可见行时，还会保存行标识摘要的前 12 字节和相对高度。

```swift
position.anchor = first.id
position.anchorY = Int((first.top - top).rounded())
```

`top` 是 `bounds.minY + adjustedContentInset.top`。若某行在可视区域顶部下方 40 pt，前面插入 100 pt 的内容，[恢复计算](../../Overlay/Viewport.swift#L229-L261)会用新行顶减去 40，再扣除顶部 inset 得到滚动偏移。虚拟化列表中未创建的行暂时找不到，只有滚动范围未变等条件满足时才允许先试旧位置，之后仍要重新认出那一行。可恢复的导航栈还需满足[预先登记的路径与当前层级](../../Overlay/Navigation.swift#L146-L207)。

## 4. 复拍为何既检查画面，又检查数据

[LoopStore.saveAfter](../../Overlay/Store.swift#L384-L469) 重读待复拍记录，检查安装号、轮次和已有图片。它使用 `round: nil` 对应的原始底图，即便 B 进入第二轮，也沿用最初圈选的参照。随后分三步判断。

1. [assess](../../Overlay/Capture.swift#L485-L521) 先核对页面与屏幕尺寸、选区、业务地址或视口。有目标标识时还要在[原选区内重新命中](../../Overlay/Capture.swift#L413-L431)。停在孤山详情，即便布局一样，只要业务地址不同就会被拒绝。
2. 普通自动复拍将两张图缩成 [48 × 80 灰度网格](../../Overlay/Capture.swift#L522-L589)，忽略向外扩展后的选区，因为这里恰好应该改变。比较点须超过 200，原图边缘点须超过 12，像素相似率至少 80%，边缘匹配率至少 65%。背景过于空白也可能需要人工核对。针对特定无锚点的顶部 `UILabel` 重排，Mac 还会[核验文字摘要、唯一性和高度变化](../../Tools/pages.py#L56-L95)。
3. **Objective-C 和 Swift/UIKit 的无 ID 创建锚点要求本人确认复拍。** 同一声明可以生成多行，创建键只说明来源。手动确认一次只授权一条，只能放行 `manualOnly` 情况。页面不符、位置不符或创建标记丢失仍会被拦下。对照 [OC 测试](../../Tests/test_objc_creation.py#L165-L179)和 [Swift 测试](../../Tests/test_swift_creation.py#L112-L137)，重复实例也无法靠 `manual=true` 通过。

需要证明时先写 `match.json`，再提交 `after.png`。Mac 的 [Queue.sync](../../Tools/workflow.py#L418-L438) 有以下判断。

```python
after = t.local / f"{uid}.{number}.after.png"
if (r["state"] == "waiting" and last["installID"] == active["id"]
        and last["result"] == "fixed" and after.is_file() and confirm_frame(t, item, last)):
    r.update(state="review", message="已采集本轮新版本，请对比后确认")
```

[confirm_frame](../../Tools/workflow.py#L24-L96) 逐项核对标注、轮次、安装号、地址和位置。带源码站点的票据要对照新包索引，创建角色还要回查旧包索引并确认手动标记。旧票据若没有地址、视口、站点，也没有独立证明文件，保留兼容分支。多页自动继续还有额外要求，须有进程编号和相符的启动目标，指定导航栈还需核实恢复层数。手动复拍、缺少启动证据或页面等待超过 45 秒，会停止自动换页，留给用户自行返回。

### 同屏三项只写成两项，如何补拍？

A、B、C 同屏时可以复用一份 PNG 字节，每条仍有独立的证明与目标文件。若 B 写入失败，手机为 B 记录错误，继续处理 C。[saveAfter](../../Overlay/Store.swift) 在离开作用域时为成功项发布清单。若发布本身也失败，[LoopTransfer](../../Overlay/Transfer.swift) 保留 `pending`，下一次 `prepare` 重新发布。A 和 C 的图片已经存在，轮询只需为 B 补拍。

有 Swift 编译器时，在仓库根目录运行 `python3 -B Tests/verify_store.py`。测试用临时目录给 B 制造写入失败，随后再让发布目标不可写。观察最后的「单项补拍和清单重试通过」。它验证真实存储 actor 的写入顺序，画面与传输清单使用替身，真机传输仍需单独验证。

**若目标已经不存在。** 用户明确结束复拍时，手机写入 `action=abandon`，同时带上当前轮号和安装号。手机暂停这一项的自动复拍，等待 Mac 核验。若合格的截图和放弃请求同时到达，Mac 先处理截图，已进入 `review` 的条目保留验收入口。可用 [跨端协议测试](../../Tests/verify_protocol.py) 对照正常结束后 `unverified` 如何在两端显示。

## 5. 实验二，给第二轮混入一张旧包证明

从仓库根目录运行，只在自动清理的临时目录里生成测试文件。这里模拟通用 UIKit 路径，`anchor` 是虚构的 24 位十六进制摘要。直接调用 `confirm_frame` 只检查证明，外层等待状态和 PNG 条件留给 `Queue.sync`。

```bash
PYTHONPATH=Tools python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from common import identifier, save
from workflow import confirm_frame

old = dict(tab="guide", scroll="places", offset=200, extent=800,
           anchor="a"*24, anchorY=40)
new = dict(old, offset=300, extent=900)
uid, build = identifier(), identifier()
item = dict(ticket=dict(id=uid, viewport=old))
last = dict(number=2, installID=build)
with TemporaryDirectory() as folder:
    target = SimpleNamespace(local=Path(folder))
    path = target.local / f"{uid}.2.match.json"
    print("无证明", confirm_frame(target, item, last))
    for name, version, position in [
        ("旧包", identifier(), new),
        ("行偏移", build, dict(new, anchorY=41)),
        ("原相对位置", build, new),
    ]:
        save(path, dict(id=uid, number=2, installID=version, viewport=position))
        print(name, confirm_frame(target, item, last))
    assert item["matched"]["viewport"]["offset"] == 300
PY
```

预期依次为 `无证明 False`、`旧包 False`、`行偏移 False`、`原相对位置 True`。最后一次偏移和范围都变了，行摘要和 `anchorY` 保持一致。[same_viewport](../../Tools/pages.py#L36-L53) 因而接受新位置。删掉新位置的 `anchor` 和 `anchorY` 再试，旧票据已有的锚点约束不能降级，最后的断言将因没有成功匹配而失败。

## 6. Mac 与真机的验收清单

以下是需要 Xcode、已配对解锁的 iPhone 和已签名开发包的检查步骤。离线实验无法验证设备传输、签名、页面动画和 UIKit 实例。

- **一直没有启动回执**　先核对所选设备和 Bundle ID，确认手机确实打开了本次开发包，再按顺序对照 `attempt.json`、`ready.txt` 和适用时的 `transfer.json`。不要拿旧回执代替本次结果。
- **A 可对比，B 仍在等待**　查看是否已停止自动换页，手动回到龙井村，关闭多余弹窗并等滚动停稳。检查 B 的最新轮号、安装号、复拍证明与图片是否配套。
- **B 无法再次匹配**　先核对是否进入了同一页面、列表是否换序、目标是否仍有唯一身份。如果目标确实已移除，明确结束本轮并保留未验证记录，重新圈选后再继续。

- **B 进入第二轮**　确认 A 仍只有一轮，回到列表看「杭州漫步」是否保留。再看 B 的文案、蓝色作用范围和正文颜色，确认效果后才接受。若改的是共用声明，也要到另一个地点确认影响范围。

## 思考题

**页面明明正确，为什么不继续自动跳转？** 看到正确画面只说明本条可以对比。用户可能刚刚手动导航到这里。缺少本次启动与目标的对应证据时，继续重启会打断用户操作。

**两张图高度相似，能否自动接受颜色修改？** 相似度检查特意避开了修改区域，且只采样灰度。它主要在判断周围环境是否一致。验收颜色需要查看实际复拍图，并结合修改要求作出决定。

[回到课程目录，完成综合练习](README.md#综合练习交付一份可以复查的修改记录) · [查看设备配置指南](../guide.md)
