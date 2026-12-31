"""单写者状态机。手机草稿、Agent 回复、安装回执、用户决定是四种不同的事实。"""
import fcntl
import recycle
import math
from pathlib import Path
import time
import agent
import common
import pages
import observations
import source_scope
import ticket_protocol as protocol
import install_recovery
from operation_log import measure
from common import HOME, Problem, exclusive, read, save, status, storage, valid_id


def valid_text(value, limit):
    """与 Swift 的 unicodeScalars.count 对齐，避免仅含空白或畸形 UTF-16 的备注流入队列。"""
    return (isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip())
            and all(not 0xD800 <= ord(c) <= 0xDFFF for c in value))


def confirm_frame(target, item, last):
    """手机用当前页面和命中元素写入证明，Mac 对比原始标注、轮次、安装与本机索引。
    PNG 和证明可能分两次到达。信息不完整时继续等待，不把不匹配的数据作为本人可接受的版本。
    """
    ticket = item["ticket"]
    primary = (ticket.get("elements") or [{}])[0]
    # 列表中的几个价格标签可以来自同一条创建语句。即使人工拍下了新图，
    # 声明仍无法区分商品。先拒绝这种歧义和缺少 site 的创建标注，再处理旧版兼容。
    if protocol.ambiguous(primary):
        return False
    if protocol.creation(primary) and not primary.get("site"):
        return False
    uid, number, build = ticket["id"], last["number"], last["installID"]
    path = target.local / f"{uid}.{number}.match.json"
    if not ticket.get("browse") and not ticket.get("viewport") and not primary.get("site") and not path.exists():
        return True  # 旧版无定位信息的自动复拍没有独立证明。
    proof = read(path, {})
    if (not isinstance(proof, dict) or proof.get("id") != uid
            or type(proof.get("number")) is not int or proof["number"] != number
            or proof.get("installID") != build or not valid_id(build)
            or proof.get("browse") != ticket.get("browse")
            or ("manual" in proof and proof["manual"] is not True)):
        return False
    verified = dict(id=uid, number=number, installID=build)
    if "reflow" in proof:
        if not pages.confirmed_reflow(ticket, proof):
            return False
        verified["reflow"] = proof["reflow"]
    elif not pages.same_viewport(ticket.get("viewport"), proof.get("viewport")):
        return False
    if proof.get("manual"):
        verified["manual"] = True
    if ticket.get("browse"):
        verified["browse"] = ticket["browse"]
    if ticket.get("viewport"):
        # 保存新包实际观察到的尺寸。锚点相同的动态列表不一定仍有旧包的绝对滚动范围。
        verified["viewport"] = proof["viewport"]
    # 历史复拍可能没有独立进程编号，可以查看，但不能触发同包自动换页。
    if valid_id(proof.get("launchID")):
        verified["launchID"] = proof["launchID"]
        for key in ("launchBrowse", "launchViewport"):
            if isinstance(proof.get(key), str) and len(proof[key]) <= 180:
                verified[key] = proof[key]
    if "restoredLayers" in proof:
        # 仅对本次启动明确指定的原票据，且确实从根逐层恢复了完整路径时标记自动跳转。
        stack = (ticket.get("viewport") or {}).get("stack")
        if (not stack or proof.get("manual") or verified.get("launchViewport") != uid
                or type(proof["restoredLayers"]) is not int or proof["restoredLayers"] != len(stack) - 1):
            return False
        verified["restoredLayers"] = proof["restoredLayers"]
    if primary.get("identifier") and proof.get("identifier") != primary["identifier"]:
        return False
    if primary.get("site"):
        from source_locations import installation_index, verified_site, is_creation
        # 仅在文件开头加一行，位置键 site 就可能改变。用同一个 identifier 分别查
        # 两次安装中各自的 site，才能判断创建标注前后是否仍指向相同结构的声明。
        site = proof.get("site")
        entry = verified_site(installation_index(target.root,build), site, primary["identifier"])
        if entry is None:
            return False
        creation = is_creation(entry)
        if creation and not proof.get("manual"):
            return False
        if protocol.creation(primary):
            if not creation:
                return False
            original = verified_site(installation_index(target.root, ticket.get("installID")),
                                     primary["site"], primary["identifier"])
            if not original or not is_creation(original):
                return False
        verified.update(identifier=primary["identifier"],site=site)
    item["matched"] = verified
    return True


def valid_ticket(ticket, uid):
    import re

    if not isinstance(ticket, dict) or not valid_id(uid) or ticket.get("id") != uid:
        return False
    finite = lambda x: type(x) in (int, float) and abs(x) < 1e15 and math.isfinite(x)

    def region(rect):
        # 圈选和可访问性元素都使用屏幕比例，允许浮点边界误差，拒绝布尔值和非有限坐标。
        return (isinstance(rect, list) and len(rect) == 4
                and all(finite(n) and 0 <= n <= 1.000001 for n in rect)
                and rect[2] > 0 and rect[3] > 0
                and rect[0] + rect[2] <= 1.000001 and rect[1] + rect[3] <= 1.000001)

    # 旧票据没有这两个字段。新元素只有展示数据和短标识，绝不接收手机指定的源码路径或行号。
    if "browse" in ticket and (not isinstance(ticket["browse"], str)
                               or not re.fullmatch(r"[a-zA-Z0-9._~-]{1,180}", ticket["browse"])):
        return False
    if "viewport" in ticket and ("browse" in ticket or not pages.valid_viewport(ticket["viewport"])):
        return False
    if "elements" in ticket:
        elements = ticket["elements"]
        if not isinstance(elements, list) or not 1 <= len(elements) <= 6:
            return False
        for item in elements:
            if (not isinstance(item, dict) or item.keys() - protocol.ELEMENT_FIELDS
                    or not valid_text(item.get("role"), 80) or not region(item.get("rect"))):
                return False
            for key, limit in (("identifier", 160), ("label", 120)):
                text = item.get(key)
                if not isinstance(text, str) or len(text) > limit or any(0xD800 <= ord(c) <= 0xDFFF for c in text):
                    return False
            if not protocol.valid_identity(item):
                return False
            if protocol.creation(item) and ("site" not in item or not re.fullmatch(
                    r"ll(?:objc|swift)\.[a-p]{20}", item["identifier"])):
                return False
            if "site" in item and (not isinstance(item["site"], str) or not re.fullmatch(r"[0-9a-f]{16}", item["site"])):
                return False
    return (ticket.get("kind") in ("ask", "fix") and type(ticket.get("sent")) is bool
            and valid_text(ticket.get("note"), 1200)
            and all(isinstance(ticket.get(key), str) and len(ticket[key]) <= 8192
                    and not any(0xD800 <= ord(c) <= 0xDFFF for c in ticket[key])
                    for key in ("context", "screen"))
            and valid_id(ticket.get("installID")) and finite(ticket.get("created")) and region(ticket.get("rect")))


def submission_ids(path):
    """发送清单只允许列举同一工程里的 UUID，不接受路径、批次号或手机提供的状态。"""
    key = path.name.removesuffix(".send.json")
    if not valid_id(key) or path.is_symlink() or not path.is_file():
        return []
    try:
        data = read(path)
    except (OSError, ValueError):
        return []
    ids = data.get("ids") if isinstance(data, dict) and data.get("id") == key else None
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 8
            or not all(valid_id(uid) for uid in ids) or len(set(ids)) != len(ids)):
        return []
    return ids


def decide(item, action, number, comment=""):
    """按轮次应用乐观并发检查，旧设备上残留的退回意见不得再开启新一轮。"""
    report = item["report"]
    if (type(number) is not int or number < 1
            or report["state"] not in protocol.REVIEWABLE or not report["rounds"]
            or report["rounds"][-1]["number"] != number):
        raise Problem("当前条目或轮次已经变化，请刷新后再验收")
    # 退回只给这条标注追加待处理意见，保留首轮答复与代码。此时还没有下一轮结果，
    # 若提前向 rounds 写一条占位记录，分批时按历史长度计算的轮号就会多加一次。
    if action == "accept":
        report.update(state="accepted", message="已由用户验收")
    elif action == "return" and valid_text(comment, 2000):
        item["pending"] = comment.strip()
        report.update(state="sent", message="已退回，等待 Codex 处理下一轮")
    else:
        raise Problem("请提供 1 至 2000 字符的退回原因")


def worker_running(root):
    """工作台只探测已有的监听锁。异常退出后系统会立即释放锁，
    即使进程来不及清除心跳，也不会把已退出的监听器显示为在线。
    """
    try:
        with (root/"native-worker.lock").open("r") as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except OSError:
        # 尚未启动、目录不可访问或不支持文件锁时一律不声称已在线。
        return False
    return False


def worker_health(root, m, health, pid=None):
    """进程在线不代表可以领取。暂停投递、断线或待人工核对时保留真实原因。"""
    if not (m.get("native") and m.get("autoWake") and m.get("bound")
            and health.get("thread") == m.get("bound")
            and (pid is None or pid == health.get("pid")) and type(health.get("at")) in (int, float)
            and 0 <= time.time() - health["at"] < 90 and worker_running(root)):
        return False, ""
    import management
    prefs = management.preferences()
    if not (prefs["connected"] and prefs["reuse_conversation"] and prefs["agent"] == "codex"):
        return False, "监听进程在线，自动投递已暂停，请核对 Agent 连接与会话复用设置"
    ready = health.get("ready") is True
    return ready, health.get("message") or ("原生 MCP 已连接" if ready else "正在等待重新连接")


class PeerBusy(Problem):
    """另一工作台仍拥有设备或源码，MCP 可把这个拒绝与传输错误区分开。"""


def require_peer_idle(c, *, transfer_only=False):
    """调用者已持有共同写锁。监听休眠和 MCP 改码期间不持写锁，仍需核对对端的持久状态。
    只读取对端已选目标，绝不临时切换 HOME 或构造会恢复任务的 Queue。
    """
    peer = common.peer_home()
    if peer is None:
        return
    try:
        selected = peer / "selection.json"
        if selected.is_symlink():
            raise PeerBusy("拒绝通过链接读取另一工作台的配置")
        other = read(selected, {})
        if not other.get("device") or not other.get("bundle"):
            return
        same_app = all(c[key] == other[key] for key in ("platform", "device", "bundle"))
        if not same_app:
            # 没有自动投递能力的纯同步不触及源码，允许不同设备分别更新本机回执。
            if transfer_only:
                return
            left, right = (Path(item.get("sourceRoot") or item["project"]).resolve() for item in (c, other))
            if not left.is_relative_to(right) and not right.is_relative_to(left):
                return
        root = peer / storage(other).name
        if root.is_symlink() or (root / "queue.json").is_symlink() or (root / "native-worker.lock").is_symlink():
            raise PeerBusy("拒绝通过链接读取另一工作台的任务")
        if worker_running(root):
            raise PeerBusy("另一工作台正在监听同一应用或源码目录，请先停止该监听")
        data = read(root / "queue.json", {})
        # 待验收、草稿、已发送但尚未分配的条目均不占有写入权。
        if data.get("mcp", {}).get("active") or any(
                row["report"]["state"] in protocol.BUSY
                for row in data.get("items", {}).values() if not row.get("archived")):
            raise PeerBusy("另一工作台正在处理同一应用或源码目录，请等待批次和复拍完成")
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError) as error:
        raise PeerBusy("无法核对另一工作台的配置和任务，请检查记录") from error


def native_waiting(data):
    """暂停监听期间手动同步可以冻结一批标注。只有从未投递的原生批次允许启动恢复。"""
    m = data.get("mcp", {})
    sid = m.get("active")
    batch = m.get("batches", {}).get(sid, {})
    return bool(m.get("native") and m.get("autoWake") and valid_id(m.get("bound"))
                and valid_id(sid) and batch.get("id") == sid and batch.get("state") == "queued"
                and batch.get("notice") == "waitingForNative" and batch.get("revisions")
                and not any(batch.get(k) for k in ("owner", "claimed", "done", "baseline", "nativeAttempt")))


def snapshot(c):
    try:
        with exclusive():
            busy = False
    except Problem:
        busy = True
    data = read(storage(c) / "queue.json", {"items": {}, "synced": 0})
    rows = sorted((row for row in data["items"].values() if not row.get("archived")),
                  key=lambda i: -i["ticket"]["created"])
    # 进度文本只在持有写入锁期间有效。用户在手机验收或切换设备后，不能再
    # 使用上一次安装的瞬时消息来表示当前设备的待办数量。
    if busy:
        message = read(HOME / "status.json", {}).get("message", "")
    elif rows:
        states = [row["report"]["state"] for row in rows]
        remaining = sum(state not in protocol.TERMINAL for state in states)
        if remaining:
            message = f"还有 {remaining} 条未完成"
        else:
            message = "全部标注已验收" if all(state == "accepted" for state in states) else "暂无待处理的标注"
    else:
        message = "已同步，暂无标注" if data["synced"] else "尚未同步"
    # 只向工作台传递会话摘要，不把文件差异、完整历史或凭据复制进界面模型。
    m = data.get("mcp", {})
    batch = m.get("batches", {}).get(m.get("active"), {})
    owner = m.get("bound") or batch.get("owner", "")
    # 与队列分开记录心跳，编辑时不需要在每个事件上重写所有历史。
    native = bool(m.get("native") and m.get("autoWake"))
    health = read(storage(c) / "native-status.json", {}) if native else {}
    ready, message_from_worker = worker_health(storage(c), m, health)
    info = dict(bound=bool(m.get("bound")), session=owner, active=bool(batch),
                sendID=m.get("active") or "", step=batch.get("step", ""),
                autoWake=bool(m.get("autoWake")), native=native, nativeReady=ready, nativeCanResume=native_waiting(data),
                nativeMessage=message_from_worker or ("专用服务未就绪" if native else ""))
    result = dict(**c, busy=busy, message=message, synced=data["synced"], items=rows, mcp=info, trash=sorted(data.get("trash", {}).values(), key=lambda r:-r["report"]["deletedAt"]))
    # 工作台频繁刷新时只读有界摘要。损坏的可选预览不能阻塞项目切换或设备同步。
    try:
        warnings = read(storage(c) / "build-warnings.json")
        if (isinstance(warnings, dict) and type(warnings.get("count")) is int
                and 0 < warnings["count"] < 2**63 and isinstance(warnings.get("examples"), list)
                and 1 <= len(warnings["examples"]) <= 3
                and all(isinstance(s, str) and len(s) <= 480 for s in warnings["examples"])):
            result["buildWarnings"] = warnings
    except (OSError, ValueError):
        pass
    return result


class Queue:
    def __init__(self, target):
        self.target = target
        self.file = target.root / "queue.json"
        self.data = read(self.file, {"items": {}, "synced": 0})
        self.rows = self.data["items"]
        self.mcp = self.data.setdefault("mcp", {})
        # 此时已持有排它锁。若上个进程意外中止，不能重复消费已写回代码的批次。
        for item in self.rows.values():
            r = item["report"]
            # 跨请求的 MCP 任务以持久化批次为准，释放文件锁让 Mac 同步并不表示中断。
            if item.get("mcpSend") and item["mcpSend"] == self.mcp.get("active"):
                continue
            if self.mcp.get("batches", {}).get(item.get("mcpSend"), {}).get("state") == "stopped":
                continue
            if r["state"] in protocol.EXECUTING:
                r.pop("operationID", None)
                item["resume"] = "install" if r["state"] == "building" else "agent"
                r.update(state="failed", message="此前操作中断，请检查差异后重试")

    def flush(self, force=False):
        for item in self.rows.values():
            if item.get("pending"):
                item["report"]["pending"] = item["pending"]
            else:
                item["report"].pop("pending", None)
        save(self.file, self.data)
        self.target.push(recycle.reports(self), force=force)
        if self.mcp.pop("syncError", None) is not None:
            save(self.file, self.data)

    def _admit_submissions(self, drafts):
        """整份清单是一次提交。即使两次拉取之间只有一张图到达，也绝不先唤醒半组任务。
        仅凭本轮已核验的草稿接单。旧清单留在设备上时，已领取、已退回或已验收的成员不会重放。
        """
        if not drafts:
            return
        # 附件和清单可以跨多轮到达。已知整组意图后先保留已到的草稿，Mac 单发和
        # MCP 的“发送全部草稿”都必须等待。每次从清单重算，不能依赖上一轮的目录顺序。
        for uid in drafts:
            row = self.rows[uid]
            if row.pop("pendingSubmission", None):
                row["report"]["message"] = "尚未发送"
        for path in sorted(self.target.local.glob("*.send.json")):
            ids = submission_ids(path)
            if not ids or any(uid in self.data.get("purged", {}) or uid in self.data.get("trash", {})
                              or (uid in self.rows and (self.rows[uid].get("archived")
                                  or self.rows[uid]["report"]["state"] != "draft")) for uid in ids):
                continue
            if not drafts.issuperset(ids):
                for uid in drafts.intersection(ids):
                    self.rows[uid]["pendingSubmission"] = path.name.removesuffix(".send.json")
                    self.rows[uid]["report"]["message"] = "手机已整批发送，等待同批附件同步完成"
                continue
            for uid in ids:
                row = self.rows[uid]
                row.pop("pendingSubmission", None)
                row["ticket"]["sent"] = True
                row["submission"] = path.name.removesuffix(".send.json")
                row["report"].update(state="sent", message="已整批发送，待 Codex 领取")
            drafts.difference_update(ids)

    def sync(self, force=False, *, notify=True):
        t = self.target
        # 在读取手机、推进复拍或触发 notify_bound 之前拦截，避免副作用发生一半才被拒绝。
        require_peer_idle(t.c, transfer_only=not (self.mcp.get("bound") and self.mcp.get("autoWake")))
        # 空闲轮询只记录失败，防止一次故障很快被成功的心跳挤出有限历史。
        with measure(t.root, "transfer", batch=self.mcp.get("active"), failures_only=True):
            t.pull()
            active = t.confirm_boot()
            if not active:
                raise Problem("当前设备运行的副本与项目不符，请从所选项目重新安装")
        # 原始标注属于圈选时的安装，覆盖安装后仍可继续查看，所以下面按历史回执收件。
        # 要从 waiting 进入 review，则必须把本轮修复的安装号与当前启动回执 active 对上。
        install_recovery.reconcile(self, active)
        drafts = set()
        for path in t.local.glob("*.json"):
            uid = path.stem
            if not valid_id(uid):
                continue
            if uid in self.data.get("purged", {}) or uid in self.data.get("trash", {}):
                continue
            ticket = read(path)
            # 诊断是附加证据。异常字段整组丢弃，不能阻止原有标注或触发扩大权限。
            if isinstance(ticket, dict) and "observations" in ticket and (
                    not observations.valid(ticket["observations"], t.c) or not source_scope.enabled(t.c, "diagnostics")):
                ticket.pop("observations")
            if not valid_ticket(ticket, uid):
                continue
            # 同 Bundle ID 不同工程副本之间不混入任务。只有本项目安装过的实例才可信。
            receipt = read(t.root / "receipts" / (ticket["installID"] + ".json"))
            if not receipt or receipt.get("target") != t.udid or receipt.get("bundle") != t.bundle:
                continue
            if not all((t.local / (uid + suffix)).is_file() for suffix in (".png", ".crop.png", ".base.png")):
                continue
            item = self.rows.setdefault(uid, dict(ticket=ticket, folder=str(t.local),
                                                  report=dict(id=uid, state="draft", message="尚未发送", rounds=[])))
            r = item["report"]
            if r["state"] == "draft":
                # 草稿未冻结，可更新为手机最新的有效快照。旧版手机仍以单张票据的 sent 提交。
                item["ticket"] = ticket
                if ticket["sent"]:
                    r.update(state="sent", message="待 Codex 领取")
                else:
                    drafts.add(uid)
            if not r["rounds"]:
                continue
            last = r["rounds"][-1]
            number = last["number"]
            after = t.local / f"{uid}.{number}.after.png"
            if (r["state"] == "waiting" and last["installID"] == active["id"]
                    and last["result"] == "fixed" and after.is_file() and confirm_frame(t, item, last)):
                r.update(state="review", message="已采集本轮新版本，请对比后确认")
            if r["state"] == "waiting" or r["state"] in protocol.REVIEWABLE:
                d = read(t.local / f"{uid}.{number}.decision.json", {})
                # 外部文件的单条错误不能影响其他标注。由 decide 统一处理过期轮次、
                # 布尔值冒充数字、未知操作和无效理由，终端直接调用时仍显示错误。
                if isinstance(d, dict) and d.get("id") == uid:
                    try:
                        if d.get("action") == "abandon":
                            # 已先处理新图。若同轮已经进入 review，迟到的放弃不能覆盖证明。
                            protocol.abandon(item, d.get("number"), d.get("installID"))
                        else:
                            decide(item, d.get("action"), d.get("number"), d.get("comment", ""))
                        if d.get("action") == "return" and active.get("identity"):
                            item["returnedAt"] = time.time()
                    except Problem:
                        continue
        # 文件遍历顺序没有业务含义。等所有草稿和复拍都检查完，再判断整组能否领取、
        # 当前页能否离开，避免扫描第一张图时就决定重启 App。
        self._admit_submissions(drafts)
        recycle.sync(self)
        pages.advance(self, active["id"])
        self.data["synced"] = time.time()
        self.flush(force=force)
        if notify and self.mcp.get("bound") and not self.mcp.get("active"):
            # 可选的线程投递只传批次号。领取权仍由 MCP 在独占锁内单独核定。
            from sends import notify_bound
            notify_bound(self)

    def action(self, args):
        if args.op == "abandon":
            # 设备可能已离线或原页面已删除。Mac 此时仍能持锁结束本轮，下次同步补发结果。
            item = self.rows.get(args.id)
            if not item:
                raise Problem("未找到对应的标注")
            protocol.abandon(item, args.number, args.installation)
            save(self.file, self.data)
            return
        self.sync()
        item = self.rows.get(args.id)
        if not item:
            raise Problem("未找到对应的标注")
        if args.op == "send":
            # 与手机同步入口遵循同一归档规则，避免旧窗口里的“发送”按钮恢复已归档任务。
            if item.get("archived") or item["report"]["state"] != "draft":
                raise Problem("只有未归档的草稿可以发送")
            if item.get("pendingSubmission"):
                raise Problem("手机已整批发送，请等待同批附件同步完成")
            item["report"].update(state="sent", message="已从 Mac 发送，等待 Codex")
        else:
            decide(item, args.op, args.number, getattr(args, "comment", ""))
        self.flush()

    def install(self, fixing, provision=False):
        require_peer_idle(self.target.c)
        # 只让成功启动的新包成为回执来源。没有复拍的上一个版本不能被无声覆盖。
        if self.mcp.get("active") and not fixing:
            raise Problem("当前批次由 MCP 会话处理，请完成或停止后再安装")
        if any(i["report"]["state"] == "waiting" for i in self.rows.values()):
            raise Problem("上次安装还有未复拍的标注，请回原页面完成截图后再安装")
        # 所有修复共用一次编译安装。首个受支持页面随启动参数下发，后续由 sync 按证明推进。
        # 老版本客户端可能已提交重复实例。仍保留已完成的修改，不能让不可能
        # 匹配的主元素进入自动导航计划，也不能将其当成通过验收的目标。
        visits = pages.plan(self.target.c, [i for i in fixing if not protocol.needs_reselection(i["ticket"])])
        options = {}
        if visits:
            first = visits[0]
            options = {"browse": first["browse"]} if first["browse"] else {"viewport_id": first["ids"][0]}
        # 一旦开始新构建就作废上一版的恢复资格。即使本次编译失败，也不能拿旧包顶替。
        if self.data.pop("pendingInstall", None) is not None:
            save(self.file, self.data)
        if fixing:
            options["batch"] = self.mcp.get("active")
            options["before_launch"] = lambda build, stamp: install_recovery.remember(self, build, stamp, fixing)
        build = self.target.install(provision, **options)
        install_recovery.attach(self, build, fixing)
        pages.start(self, build, visits)
        self.sync(force=True)
        # 等待首屏自动复拍。若用户仍需导航，保留 waiting，后续 sync 再收取。
        for _ in range(6 if self.target.sim else 2):
            if all(i["report"]["state"] != "waiting" for i in fixing):
                break
            time.sleep(1)
            self.sync()
        status("已安装，等待回到原页面" if any(i["report"]["state"] == "waiting" for i in fixing)
               else ("本批含未验证的修改，请查看任务详情" if any(i["report"]["state"] == "unverified" for i in fixing)
                     else "本轮复拍完成，等待验收" if fixing else "已安装并收到组件启动回执"))

    def run(self, retry=False):
        require_peer_idle(self.target.c)
        if self.mcp.get("bound") or self.mcp.get("active"):
            raise Problem("项目已由 MCP 会话负责，请在已绑定的对话中继续或先解除绑定")
        # 如果安装步骤失败，容器可能还不存在，或仍运行旧包。这时应直接重试
        # 安装已经改好的工程，不能先要求旧包提供本次回执，也不能再让模型改一次。
        retry_install = retry and any(i.get("resume") == "install" for i in self.rows.values())
        if retry_install and install_recovery.before_retry(self):
            status("已补收当前安装的启动回执，无需重装")
            return
        if not retry_install:
            self.sync()
        if any(i["report"]["state"] == "waiting" for i in self.rows.values()):
            status("已安装，请回到标注页面完成复拍")
            return
        failed = [i for i in self.rows.values() if i["report"]["state"] == "failed"]
        if failed and not retry:
            status("有未处理的失败，请核对差异后重试")
            return
        if retry and not failed:
            raise Problem("当前没有失败任务")
        from sends import next_group
        ids = [uid for uid, row in self.rows.items() if row["report"]["state"] == "sent"
               and not row.get("archived") and not row.get("mcpSend")]
        batch = failed if retry else [self.rows[uid] for uid in next_group(self, ids)]
        if not batch:
            return
        fixing = [i for i in batch if i.get("resume") == "install"]
        try:
            if fixing:
                for i in fixing:
                    i["report"].update(state="building", message="正在重试安装，保留上一份答复")
                # 上次安装中断时容器可能尚不存在。先保存本地检查点，直到收到
                # 新包的启动凭证才向设备推送，重试不会再执行一次 Codex。
                save(self.file, self.data)
            else:
                # 每次重试分配新执行号，迟到的停止请求不能中断下一次处理。
                run = common.identifier()
                watch = recycle.LocalWatch(self, batch, run)
                for item in batch:
                    item["report"].update(state="working", operationID=run, message="Codex 已领取本批任务")
                self.flush()
                try:
                    replies = agent.resolve(self.target, batch, check_stop=watch.check)
                except recycle.LocalStop:
                    for item in batch:
                        report = item["report"]
                        recycle.advance(report)
                        report.update(state="stopped", message="本批已停止，未写回临时副本")
                        item.pop("resume", None)
                    # 本地停止结论先落盘。离线时由下一次同步补传，不能因此重新投递。
                    from sends import commit
                    for item in batch:
                        item["report"].pop("operationID", None)
                    commit(self)
                    status("本批已停止")
                    return
                finally:
                    for item in batch:
                        item["report"].pop("operationID", None)
                    watch.marker.unlink(missing_ok=True)
                for item in batch:
                    r = item["report"]
                    a = replies[r["id"]]
                    request = item.pop("pending", item["ticket"]["note"])
                    r["rounds"].append(dict(number=len(r["rounds"])+1, request=request, reply=a["reply"],
                                            result=a["result"], installID=""))
                    item.pop("resume", None)
                    if a["result"] == "fixed":
                        r.update(state="building", message="修改已写回，正在构建新包")
                        fixing.append(item)
                    else:
                        r.update(state="answered", message="已收到回复")
                self.flush()
            if fixing:
                self.install(fixing)
            else:
                status("本批已答复，无需重新安装")
        except BaseException as error:
            for item in batch:
                r = item["report"]
                if r["state"] in protocol.EXECUTING:
                    item["resume"] = "install" if r["state"] == "building" else "agent"
                    r.update(state="failed", message="中断或失败，请在 Mac 检查后重试")
            # 原始错误仅给 Mac 用户，避免将编译日志、路径或其他私人信息发回手机。
            save(self.file, self.data)
            raise
