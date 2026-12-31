"""只在队列写锁内操作。删除和恢复仅移动原记录，过期后只保留防重放所需的来源编号。"""
import time
import shutil
import re
from common import Problem, valid_id, read

RETENTION = 30 * 86400
IDLE = {"draft", "accepted", "answered", "review", "failed", "withdrawn", "stopped", "unverified"}
ALLOWED = {"delete": IDLE | {"sent"}, "restore": IDLE, "withdraw": {"sent"},
           "resend": {"withdrawn", "stopped"}}


def matches(row, entry):
    """同一张标注可反复发送。版本隔离同一轮内的撤销再发送，轮次隔离后续退回。"""
    if not isinstance(entry, dict) or not row or row.get("archived"):
        return False
    report = row["report"]
    return (entry.get("id") == row["ticket"]["id"] and entry.get("source") == row["ticket"]["installID"]
            and entry.get("state") == report["state"] and type(entry.get("round")) is int
            and entry["round"] == len(report["rounds"]) and type(entry.get("version")) is int
            and entry["version"] == report.get("trashVersion", 0))


def advance(report):
    report["trashVersion"] = report.get("trashVersion", 0) + 1


def finish_stop(q, batch):
    """以一次执行为停止单位。保留已完成的答复、历史和源码，不让旧请求重新取得写入权。"""
    if q.mcp.get("active") != batch["id"] or batch["state"] not in ("working", "stopping"):
        raise Problem("批次已变化，不能停止")
    for uid in batch["revisions"]:
        row = q.rows[uid]
        row.pop("mcpSend", None)
        r = row["report"]
        if r["state"] in ("working", "stopping", "building"):
            advance(r)
            r.update(state="stopped", message="本批处理已停止，未回滚已有源码修改")
    batch.update(state="stopped", owner="", cancelled=True, step="本人已停止本批处理")
    q.mcp.pop("active", None)


def request_stop(q, entry, batch):
    """只接受与界面看到的执行号相同的请求，不能用旧轮按钮中断下一个回合。"""
    uid = entry["id"]
    row = q.rows[uid]
    run = entry.get("runID")
    if not valid_id(run) or row["report"]["state"] != "working":
        raise Problem("任务已经结束或进入构建，请刷新后检查")
    if row["report"].get("operationID") == run and not row.get("mcpSend"):
        # 本地执行器持锁时自己读取手机请求，退出子进程后才切到 stopped。
        row["report"].update(state="stopping", message="已请求停止本批，等待执行器退出")
        advance(row["report"])
        return
    if (batch.get("id") != run or batch.get("state") != "working" or uid not in batch["revisions"]
            or row.get("mcpSend") != run or uid in batch["done"]):
        raise Problem("本轮归属已变化，请刷新后重试")
    if not batch.get("nativeAttempt"):
        # 外部 MCP 客户端由用户持有。撤销该批的领取、答复和安装资格，不终止用户自己的进程。
        finish_stop(q, batch)
        return
    # 原生执行尚可能修改源码。先封闭工具调用，再由拥有 turn 的服务中断并确认退出。
    batch.update(state="stopping", step="已请求停止本批，等待 Codex 确认")
    for member in batch["revisions"]:
        r = q.rows[member]["report"]
        if r["state"] in ("working", "building"):
            advance(r)
            r.update(state="stopping", message=batch["step"])


def change(q, request, now):
    """整组先校验再提交。旧客户端不传 action，继续按原来的删除和恢复语义处理。"""
    restore = request.get("restore")
    op = request.get("action", "restore" if restore else "delete")
    entries = request.get("entries")
    if (type(restore) is not bool or op not in ("delete", "restore", "withdraw", "stop", "resend")
            or restore != (op == "restore") or not isinstance(entries, list)
            or not 1 <= len(entries) <= 500 or (op == "stop" and len(entries) != 1)):
        raise Problem("操作无效或记录数量超出限制")
    trash = q.data.setdefault("trash", {})
    source, dest = (trash, q.rows) if restore else (q.rows, trash)
    batches = q.mcp.get("batches", {})
    batch = batches.get(q.mcp.get("active"), {})
    pending = batch.get("revisions", {})
    ids = set()
    for entry in entries:
        uid = entry.get("id") if isinstance(entry, dict) else None
        if (not valid_id(uid) or uid in ids or uid in dest or not matches(source.get(uid), entry)):
            raise Problem("记录已变化，请刷新后重试")
        row, state = source[uid], entry["state"]
        if op == "stop":
            return request_stop(q, entry, batch)
        # 等待唤醒也是已排队。未发生领取时可以只移走选中的成员，不重建同批剩余项。
        queued = (state == "sent" and batch.get("state") == "queued"
                  and not any(batch.get(k) for k in ("owner", "claimed", "baseline", "done"))
                  and pending.get(uid) == entry["round"] + 1)
        old = batches.get(row.get("mcpSend"), {})
        paused = state == "sent" and old.get("state") == "stopped" and uid in old.get("revisions", {})
        if (row.get("pendingSubmission") or state not in ALLOWED[op] or (uid in pending and not queued) or (row.get("mcpSend") and not paused)
                or (restore and now >= row["report"]["deletedAt"] + RETENTION)):
            raise Problem("任务已被领取或状态变化，请刷新后重试。处理中的任务请先停止")
        ids.add(uid)
    for uid in ids:
        row = source[uid]
        r = row["report"]
        advance(r)
        if r["state"] == "sent":
            if uid in pending:
                del pending[uid]
                if not pending:
                    batch.update(state="stopped", owner="", cancelled=True, step="已撤销全部待领取标注")
                    q.mcp.pop("active", None)
            row.pop("mcpSend", None)
            # 独立静止状态避免旧 send.json、ticket.sent 或上一轮退回凭证触发自动重投。
            r.update(state="withdrawn", message="已撤销发送，保留原标注和历史")
        if op == "resend":
            row.pop("submission", None)
            row.pop("returnedAt", None)
            # 旧执行已失效，重新领取前不能展示前一次定位或沿用其停止凭证。
            r.pop("sendID", None)
            r.pop("sourceLocations", None)
            r.update(state="sent", message="已重新发送，等待领取")
        elif op in ("delete", "restore"):
            if restore:
                r.pop("deletedAt", None)
            else:
                r["deletedAt"] = now
            dest[uid] = source.pop(uid)


def submit_mac(q, request):
    """Mac 是领取状态的唯一写入方。撤销时先在本地落盘，手机离线不能让任务继续被领取。
    草稿、验收等状态可能有尚未同步的手机决定，仍须先收齐再改动。
    """
    from sends import commit
    entries = request.get("entries")
    local = request.get("action") == "stop" or (
        isinstance(entries, list) and all(isinstance(e, dict) and e.get("state") in
                                          ("sent", "withdrawn", "stopped") for e in entries))
    if not local:
        q.sync(notify=False)
    change(q, request, time.time())
    commit(q, push=not local)
    if local:
        active = q.mcp.get("batches", {}).get(q.mcp.get("active"), {})
        if active.get("state") == "stopping":
            # 立即释放队列锁，让正在等回合结束的执行器先发中断。确认后由它同步给手机。
            return
        try:
            q.sync(notify=False)
        except (Problem, OSError) as error:
            raise Problem("本地决定已保存，待手机重新连接后同步") from error
    if q.mcp.get("syncError"):
        raise Problem("本地决定已保存，待手机重新连接后同步")


def sync(q):
    """先接收正常发送与退回，再受理删除。未传完整的票据保留到下次，不接收半批。"""
    now = time.time()
    trash = q.data.get("trash", {})
    for path in q.target.local.glob("*.trash.json"):
        try:
            req = read(path)
        except (ValueError, OSError):
            continue
        if not isinstance(req, dict) or not valid_id(req.get("id")) or path.name != req["id"]+".trash.json":
            continue
        entries = req.get("entries")
        if not isinstance(entries, list) or not entries or len(entries)>500:
            continue
        if not all(isinstance(e, dict) and valid_id(e.get("id")) for e in entries):
            continue
        rows = [q.rows.get(e["id"]) or trash.get(e["id"]) for e in entries]
        if any((row["ticket"]["installID"] if row else q.data.get("purged", {}).get(e["id"])) != e.get("source")
               or not valid_id(e.get("source")) for row,e in zip(rows, entries)):
            continue
        matching = [row for row,e in zip(rows, entries)
                    if row and row["report"].get("trashVersion", 0) == e.get("version")]
        if not matching:
            continue
        # 发送清单、附件和撤销请求并非同一次到达。暂缓整组，等完整提交可核对再消费版本。
        if any(row and row["report"]["state"] == "draft" and e.get("state") == "sent"
               and row["report"].get("trashVersion", 0) == e.get("version")
               for row, e in zip(rows, entries)):
            continue
        try:
            change(q, req, now)
            trash = q.data["trash"]
        except Problem:
            # 消耗已发生状态冲突的请求，禁止以后状态回到原值时自动重放。
            for row in matching:
                r = row["report"]
                r["trashVersion"] = r.get("trashVersion", 0) + 1
    # 只在实际有记录到期时扫描批次，空闲轮询不遍历完整的 Agent 历史。
    expired = False
    for uid,row in list(trash.items()):
        if valid_id(uid) and now >= row["report"]["deletedAt"] + RETENTION:
            q.data.setdefault("purged", {})[uid] = row["ticket"]["installID"]
            del trash[uid]
            expired = True
    if not expired:
        return
    # 同批仍有成员时保留共享的构建凭证。只移除不再有成员的已结束批次。
    gone = q.data.get("purged", {})
    for sid,b in list(q.mcp.get("batches", {}).items()):
        revisions = b.get("revisions", {})
        if not revisions or b.get("state") not in ("closed", "stopped") or not valid_id(sid):
            continue
        # 部分成员过期时仅移除该成员的文字和回复，其他成员仍可查看共享的差异。
        if not all(i in gone for i in revisions):
            if any(i in gone for i in revisions):
                for field in ("done", "sourceLocations"):
                    for uid in list(b.get(field, {})):
                        if uid in gone:
                            del b[field][uid]
                b["requests"] = {key: value for key,value in b.get("requests", {}).items()
                                 if value.get("id") not in gone}
                b["steps"] = [step for step in b.get("steps", []) if step.get("id") not in gone]
            continue
        if sid != q.mcp.get("active"):
            q.data.setdefault("expiredSends", []).append(sid)
            del q.mcp["batches"][sid]
            if q.mcp.get("last") == sid:
                q.mcp.pop("last", None)


def reports(q):
    """先持久化清理凭证，再清理缓存。即使离线或重传旧文件，也不会复活历史记录。"""
    result = [row["report"] for row in q.rows.values()]
    result.extend(row["report"] for row in q.data.get("trash", {}).values())
    gone = q.data.get("purged", {})
    if not gone:
        return result
    folder = q.target.local
    if folder.resolve() != folder:
        raise Problem("附件目录不能是链接")
    for f in folder.iterdir():
        uid, _, ext = f.name.partition(".")
        if uid in gone and valid_id(uid) and re.fullmatch(
                r"json|(?:crop\.|base\.)?png|\d+\.(?:after\.png|(?:decision|match)\.json)", ext):
            f.unlink(missing_ok=True)
    # 只清除该队列下已经没有存活成员的批次副本。禁止使用票据传入的任意路径。
    for sid in list(q.data.get("expiredSends", [])):
        if not valid_id(sid) or sid in q.mcp.get("batches", {}):
            continue
        archive = q.target.root / "sends" / sid
        if archive.resolve() != archive:
            raise Problem("批次缓存目录不能是链接")
        if archive.is_dir():
            shutil.rmtree(archive)
        q.data["expiredSends"].remove(sid)
    for uid, source in gone.items():
        if valid_id(uid) and valid_id(source):
            result.append(dict(id=uid, state="purged", message="", rounds=[], purgeSource=source))
    return result


class LocalStop(Problem):
    """只中断当前独立执行器。调用方等自己的子进程退出后再提交停止结果。"""


def signal_local(root, request):
    """独立 CLI 在处理期间持有工作台写锁。Mac 只能投递限定到该次执行的意图。
    队列仍只由原执行器写，客户端不能传进程号、路径或跨执行复用的取消信号。
    """
    if request.get("action") != "stop":
        return False
    entries = request.get("entries")
    if (request.get("restore") is not False or not isinstance(entries, list) or len(entries) != 1
            or not isinstance(entries[0], dict) or not valid_id(entries[0].get("id"))):
        raise Problem("无效的停止请求")
    entry = entries[0]
    row = read(root / "queue.json", {}).get("items", {}).get(entry["id"])
    if not row or not row["report"].get("operationID"):
        return False
    run = entry.get("runID")
    if (not valid_id(run) or not matches(row, entry) or entry["state"] != "working"
            or row["report"]["operationID"] != run or row.get("mcpSend") or root.resolve() != root):
        raise Problem("该执行已结束或已变化")
    from common import save
    save(root / ("stop-" + run + ".json"), request)
    return True


class LocalWatch:
    """轮询自有执行的轻量信号。手机沿用原有传输，不在单独线程中操作同一份队列。"""
    def __init__(self, q, batch, run):
        self.q, self.batch = q, batch
        self.marker = q.target.root / ("stop-" + run + ".json")
        self.next_pull = time.monotonic() + 4

    def check(self, final=False):
        # 在源码写回前做最后一次核对。手机离线不能冒充收到过停止决定。
        if final or time.monotonic() >= self.next_pull:
            try:
                self.q.sync()
            except (Problem, OSError):
                pass
            self.next_pull = time.monotonic() + 4
        if any(row["report"]["state"] == "stopping" for row in self.batch):
            raise LocalStop("本人已请求停止")
        if self.marker.is_file() and not self.marker.is_symlink():
            intent = read(self.marker)
            entries = intent.get("entries") if isinstance(intent, dict) else None
            if isinstance(entries, list) and len(entries) == 1 and intent.get("action") == "stop":
                entry = entries[0]
                if any(matches(row, entry) and row["report"].get("operationID") == entry.get("runID")
                       for row in self.batch):
                    raise LocalStop("本人已请求停止")
