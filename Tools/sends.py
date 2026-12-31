"""跨 MCP 请求的批次与交付。写入调用者须持有 common.exclusive，编辑期间不占锁。"""
import difflib
import hashlib
from pathlib import Path
import re
import subprocess
import time

import agent
import pages
from source_locations import locate
from operation_log import measure
from ticket_protocol import REVIEWABLE
from target_scope import editor_root
from common import edit_root, Problem, identifier, read, save, save_bytes, valid_id


class Refused(Problem):
    """业务拒绝与传输错误分开。客户端可以凭 code 判断是否应重试同一次调用。"""
    def __init__(self, code, line, retry=False):
        super().__init__(line)
        self.code, self.retry = code, retry


def require_command(args):
    if args.get("from_command") is not True:
        raise Refused("commandRequired", "此操作需要用户在当前对话中明确提出")


def pending(q):
    return [uid for uid, row in q.rows.items()
            if not row.get("archived") and row["report"]["state"] == "sent"
            and q.mcp.get("batches", {}).get(row.get("mcpSend"), {}).get("state") != "stopped"]


def active(q):
    return q.mcp.get("batches", {}).get(q.mcp.get("active"))


def commit(q, push=True):
    """先持久化，再尝试发送。离线时保留结果，下一次同步只补传，不重放构建。"""
    save(q.file, q.data)
    if not push:
        return
    try:
        q.flush()
        q.mcp.pop("syncError", None)
    except (Problem, OSError) as error:
        q.mcp["syncError"] = str(error)[:300]
    save(q.file, q.data)


def next_group(q, ids):
    """MCP 和独立运行入口共用同一条分批规则，避免切换处理模式后拆分或拼接手机清单。"""
    # 同一次轮询可能看到多次发送。每份手机清单单独领取，退回只合并同一清单同一轮，
    # 不因重读旧清单而把其他已验收项带入。未使用清单的旧版保留原来的合批方式。
    def group(uid):
        row = q.rows[uid]
        if row.get("submission"):
            rounds = row["report"]["rounds"]
            if rounds and row.get("returnedAt"):
                return ("return", row["submission"], len(rounds))
            return ("return", uid) if rounds else ("send", row["submission"])
        return None
    if not any(q.rows[uid].get("submission") for uid in ids):
        return ids
    order = lambda uid: (q.rows[uid]["ticket"]["created"], uid)
    chosen = group(min(ids, key=order))
    return sorted((uid for uid in ids if group(uid) == chosen), key=order)


def allocate(q, ids):
    """一批冻结每个条目下一轮的编号。中途新来的标注留给下一批。"""
    if active(q):
        raise Refused("busy", "请先处理当前批次")
    eligible = set(pending(q))
    if not ids or any(uid not in eligible for uid in ids):
        raise Refused("revisionChanged", "标注已经变更，请重新读取")
    # submission 记录手机上一起发送的标注，batch.id 标识这次处理。
    # 若首批 A、B 中只退回 B，新批次沿用 B 的标注 ID，revisions 只含 B 的第 2 轮。
    ids = next_group(q, ids)
    batch = dict(id=identifier(), state="queued", owner="", created=time.time(),
                 revisions={uid: len(q.rows[uid]["report"]["rounds"]) + 1 for uid in ids},
                 done={}, steps=[], requests={}, step="已发送，等待会话领取")
    q.mcp.setdefault("batches", {})[batch["id"]] = batch
    q.mcp["active"] = batch["id"]
    return batch


def notify_bound(q):
    """仅显式授权后，用固定提示向匹配的线程投递一次。故障时须手动核对状态。
    先存投递意图，避免 CLI 已入队但进程异常退出后无限发送同一条提醒。
    """
    m = q.mcp
    if not m.get("autoWake") or not valid_id(m.get("bound")) or active(q) or not pending(q):
        return
    if any(i["report"]["state"] == "waiting" for i in q.rows.values()):
        return
    from management import preferences
    prefs = preferences()
    if not (prefs["connected"] and prefs["reuse_conversation"] and prefs["agent"] == "codex"):
        return
    # 手机逐项决定会分多次到达。只在同一清单仍有人待验收时短暂等候，全部决定后立即领取。
    # 使用落盘的首次退回时间，监听重启不会延长等待；超时后晚到的退回另开一批。
    ids = next_group(q, pending(q))
    row = q.rows[ids[0]]
    if row.get("submission") and row.get("returnedAt"):
        start = min(q.rows[uid]["returnedAt"] for uid in ids)
        if (0 <= time.time() - start < 35 and any(
                not other.get("archived") and other.get("submission")==row["submission"]
                and other["report"]["state"] in REVIEWABLE
                and len(other["report"]["rounds"])==len(row["report"]["rounds"])
                for other in q.rows.values())):
            return
    batch = allocate(q, ids)
    if m.get("native"):
        # 专用 App Server 由项目进程在锁外驱动。旧工作台即使恰好先同步到手机，
        # 也只负责冻结批次，绝不再向共享 daemon 重复投递。
        batch["notice"] = "waitingForNative"
        commit(q, False)
        return
    batch["notice"] = "sending"
    commit(q, False)
    try:
        # 不拼接 shell，绝不转发手机上的自由文本、路径或图像作为会话指令。
        result = subprocess.run(["codex", "queue", "--thread", m["bound"], "--resume",
                                 "--message", "$looplab " + batch["id"]],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        batch["notice"] = ("failed" if result.returncode else
                           "queuedResumeUnconfirmed" if result.stderr.strip() else "queued")
    except (OSError, subprocess.TimeoutExpired):
        batch["notice"] = "unconfirmed"
    commit(q, False)


def source_files(q):
    """快照和写回共用同一根目录。编辑器、其他目标和不在授权目录内的依赖都不参与。"""
    return agent.project_sources(q.target.c)


def _last_match(row):
    """复拍只证明某一轮安装的首要控件。退回或重开后，不得复用更早轮次的旧证明。"""
    ticket, proof = row["ticket"], row.get("matched")
    rounds = row["report"]["rounds"]
    if not isinstance(proof, dict) or not rounds or not ticket.get("elements"):
        return None
    last = rounds[-1]
    identifier = ticket["elements"][0]["identifier"]
    if (last.get("result") != "fixed" or proof.get("id") != ticket["id"]
            or type(proof.get("number")) is not int or proof["number"] != last["number"]
            or not valid_id(proof.get("installID")) or proof["installID"] != last["installID"]
            or proof.get("browse") != ticket.get("browse")
            or not pages.same_viewport(ticket.get("viewport"), proof.get("viewport"))
            or not identifier.strip() or proof.get("identifier") != identifier
            or not isinstance(proof.get("site"), str) or not re.fullmatch(r"[0-9a-f]{16}", proof["site"])):
        return None
    return proof


def source_locations(q, rows, files=None):
    """仅领取及单条查看走定位。旧标注不识别自由文本，也无需额外读源码。"""
    tickets, tails = [], {}
    for row in rows:
        ticket = row["ticket"]
        match = _last_match(row)
        if match is None:
            tickets.append(ticket)
            continue
        # 原票据、元素和截图永久对应首次圈选。仅为本次查询构造新首元素，使用复拍时的
        # 安装索引。其余元素没有复拍证明，仍须独立核对原始安装，不能套用首元素的新版本。
        uid, elements = ticket["id"], ticket["elements"]
        primary = dict(elements[0], site=match["site"])
        tickets.append(dict(id=uid, installID=match["installID"], elements=[primary]))
        if len(elements) > 1:
            # 暂时分开首尾元素，再合并下标；内部键不与真实 UUID 冲突，也不会落盘或发送。
            tails[uid] = uid + ":tail"
            tickets.append(dict(id=tails[uid], installID=ticket["installID"], elements=elements[1:]))
    if any(t.get("elements") for t in tickets):
        if files is None:
            try:
                files = source_files(q)
            except (Problem, OSError, UnicodeError):
                # 历史记录的工程可能离线。不可用时不返回缓存的旧行号，图片和原需求仍可查阅。
                files = {}
        locations = locate(q.target.root, tickets, files)
        for uid, tail in tails.items():
            locations[uid].extend(dict(item, elementIndex=item["elementIndex"] + 1)
                                  for item in locations.pop(tail))
        return locations
    return {t["id"]: [] for t in tickets}


def take(q, batch, session, takeover=False):
    if batch["owner"] and batch["owner"] != session:
        if not takeover:
            raise Refused("busy", "另一会话已领取此批次")
        batch.setdefault("previous", []).append(batch["owner"])
    files = None
    # 首次领取后锁会释放，另一条请求可能在编辑途中接管。同一批只能取一次基线，
    # 否则接管时已经改过的文件会变成新的“原文”，changes 就看不到前一会话的改动。
    if "baseline" not in batch:
        # 保存本批基线供重连、证据及差异核验，原始文件不会作为 MCP 文本返回给模型。
        base = q.target.root / "sends" / batch["id"] / "before"
        files = source_files(q)
        work = editor_root(q.target.c)
        isolated = work != edit_root(q.target.c)
        if isolated:
            batch["isolated"] = True
        batch["baseline"] = {}
        for name, text in files.items():
            raw = text.encode()
            save_bytes(base / name, raw)
            if isolated:
                # 同一批次断线重领保留已编辑的副本。只有首次领取才填充工作目录。
                destination = work / name
                if destination.resolve() != destination:
                    raise Problem("源码副本含链接，未开始本轮编辑")
                save_bytes(destination, raw)
            batch["baseline"][str(name)] = hashlib.sha256(raw).hexdigest()
    batch.update(owner=session, state="working", step="当前会话已领取，正在查看标注")
    if q.mcp.get("native"):
        batch.update(claimed=time.time(), notice="nativeClaimed")
    rows = []
    for uid in batch["revisions"]:
        if uid in batch["done"]:
            continue
        row = q.rows[uid]
        rows.append(row)
        if row.get("mcpSend") == batch["id"]:
            # 转交或重试可以复用 sendID 和轮次，递增快照版本以拒绝前一领取者的旧停止请求。
            from recycle import advance
            advance(row["report"])
        row["mcpSend"] = batch["id"]
        row["report"].update(state="working", message=batch["step"])
    # 复用首次领取的基线快照。接管时重新读取当前源码，保留已结案条目原有的审计记录。
    locations = source_locations(q, rows, files)
    batch.setdefault("sourceLocations", {}).update(locations)
    for row in rows:
        # 活动批次结束后 mcpSend 会释放，手机和桌面仍需展示这一轮实际领取时的批次与来源。
        row["report"].update(sendID=batch["id"], sourceLocations=locations.get(row["ticket"]["id"], []))
    commit(q)
    return locations


def check_owner(q, args, session, require_item=True):
    send = args.get("send_id") or q.mcp.get("active")
    batch = q.mcp.get("batches", {}).get(send)
    if not batch:
        raise Refused("notClaimed", "先领取本批标注")
    if session != batch["owner"] and session in batch.get("previous", []):
        raise Refused("handedOver", "该批次已经转交，请停止写入")
    if batch["state"] in ("stopping", "stopped"):
        raise Refused("stopped", "该批次已停止")
    if batch["owner"] != session:
        raise Refused("otherSession", "本批次归属其他会话")
    if not require_item:
        return batch
    uid = args.get("id")
    if send != q.mcp.get("active") or uid not in batch["revisions"]:
        raise Refused("notClaimed", "当前标注不属于该活动批次")
    row = q.rows[uid]
    if row.get("archived"):
        raise Refused("archived", "该条已归档")
    revision = batch["revisions"][uid]
    if (row.get("mcpSend") != send or args.get("revision", revision) != revision
            or (uid not in batch["done"] and len(row["report"]["rounds"]) + 1 != revision)):
        raise Refused("revisionChanged", "当前标注的轮次已变更")
    return batch


def paths(q, batch, args):
    """只接受基线已有的项目相对路径。拒绝软链接替换、绝对路径及越界目录。"""
    files = args.get("files", [])
    root = editor_root(q.target.c)
    for file in files:
        if (file not in batch["baseline"] or (root / file).resolve() != root / file
                or not (root / file).is_file()):
            raise Refused("invalidPaths", "仅支持当前业务目录已登记的源码相对路径", True)
    return files


def progress(q, args, session):
    batch = check_owner(q, args, session)
    uid = args["id"]
    if (batch["state"] == "buildFailed" and batch["done"].get(uid, {}).get("as") != "fixed"):
        raise Refused("sendClosed", "提问没有待修复的构建")
    if batch["state"] not in ("working", "buildFailed") or (
            uid in batch["done"] and batch["state"] != "buildFailed"):
        raise Refused("sendClosed", "该条已答复")
    files = paths(q, batch, args)
    if not (args.get("stage") or args.get("step") or files):
        raise Refused("invalidStep", "请提供处理步骤", True)
    step = args.get("step", "正在处理本轮反馈")
    batch["step"] = step
    batch["steps"].append(dict(id=uid, step=step, at=time.time(), files=files))
    row = q.rows[uid]
    row["report"].update(message=step, state="building" if batch["state"]=="buildFailed" else "working")
    commit(q)
    return dict(state="working", id=uid, send_id=batch["id"], step=step,
                synced="syncError" not in q.mcp, line=step)


def changes(q, batch):
    """从本次领取的目录实际计算差异，不能使用回复里自称改动的文件替代证据。"""
    files = (agent.sources(editor_root(q.target.c), mixed=True)
             if batch.get("isolated") else source_files(q))
    if {str(p) for p in files} != set(batch["baseline"]):
        raise Refused("invalidEvidence", "本批出现源码增删，请检查工作副本", True)
    archive = q.target.root / "sends" / batch["id"]
    patch, modified, staged = [], [], {}
    for path, text in files.items():
        key = str(path)
        digest = hashlib.sha256(text.encode()).hexdigest()
        if digest == batch["baseline"][key]:
            continue
        staged[key] = digest
        modified.append(key)
        before = (archive / "before" / path).read_bytes().decode()
        patch.extend(difflib.unified_diff(before.splitlines(True), text.splitlines(True),
                                          "a/" + key, "b/" + key))
    save_bytes(archive / "changes.diff", "".join(patch).encode())
    if batch.get("isolated"):
        batch["staged"] = staged
    return modified


def apply_workspace(q, batch):
    """首次交付与构建回修共用同一校验。只有上一次已写入的版本可以作为回修的起点。"""
    if not batch.get("isolated"):
        return
    config = q.target.c
    original = source_files(q)
    work = editor_root(config)
    if work == edit_root(config):
        raise Problem("本轮编辑范围已失效，请重新登记工程")
    edited = agent.sources(work, mixed=True)
    baseline = batch["baseline"]
    if set(map(str, original)) != set(baseline) or original.keys() != edited.keys():
        raise Refused("invalidPaths", "已登记的文件清单发生变化，未写回工程")
    # 批次的首次写回和每次构建回修各有一份独立计划。同一次交付若在中途退出，
    # 队列尚未记下 applied，仍能凭该次失败编号找到原计划，继续剩余文件。
    attempt = batch.get("buildFailureID", "initial")
    if attempt != "initial" and not valid_id(attempt):
        raise Refused("invalidEvidence", "本轮回修编号无效")
    archive = q.target.root / "sends" / batch["id"] / "writes" / attempt
    staged = batch["staged"]
    try:
        agent.apply_edits(edit_root(config), original, edited, archive, mixed=True, config=config,
                          baseline={**baseline, **batch.get("applied", {})}, desired={**baseline, **staged})
    except Problem as error:
        raise Refused("invalidEvidence", str(error)) from error
    batch["applied"] = dict(staged)


def finish(q, batch, install):
    """终态与回执共同提交。被退回时旧批次保持关闭，后续须重新申请一个批次。"""
    # closed 结束的是会话交付。共用一次安装的两条标注可以一条已进入 review，
    # 另一条仍在等用户打开详情页。各自的状态随后由 Queue.sync 按复拍结果推进。
    batch.update(state="closed", install=install, finished=time.time())
    batch["step"] = {"installed": "已安装并收到启动回执", "notRequired": "已答复，无需安装",
                     "waived": "本次跳过安装，未验证修复"}[install]
    q.mcp["last"] = batch["id"]
    q.mcp.pop("active", None)
    for uid in batch["revisions"]:
        q.rows[uid].pop("mcpSend", None)
    # 编辑时收到的第二批不应污染上一批的答复。只有上一版完成复拍才允许
    # 同一会话连续处理后续标注，避免后面的安装覆盖仍待复拍的画面。
    if (not q.mcp.get("native") and pending(q) and not any(i["report"]["state"] == "waiting" for i in q.rows.values())
            and q.mcp.get("bound") == batch["owner"]):
        batch["nextSend"] = allocate(q, pending(q))["id"]
    commit(q)


def recover_install(q):
    """仅供已经取得跨进程写锁的新命令调用。活跃安装全程持锁，故这里必是上次意外中止。
    回执已经持久化时只补登记。其余情况保留答复和差异，要求显式重试，绝不自动重装。
    """
    batch = active(q)
    if not batch or batch["state"] != "installing":
        return
    # 进程可能在写完 installed.json、还没填入轮次时中止。此时只补登记，不再触碰安装。
    import install_recovery
    if install_recovery.reconcile(q, read(q.target.root / "installed.json", {})):
        return
    fixed = [q.rows[uid]["report"] for uid, a in batch["done"].items() if a["as"] == "fixed"]
    ids = {r["rounds"][-1]["installID"] for r in fixed}
    installed = read(q.target.root / "installed.json", {})
    if (len(ids) == 1 and installed.get("id") in ids and valid_id(installed.get("id"))
            and installed.get("target") == q.target.udid and installed.get("bundle") == q.target.bundle):
        batch["installID"] = installed["id"]
        finish(q, batch, "installed")
        return
    batch.update(state="buildFailed", buildFailureID=identifier(), install="failed",
                 failure="安装命令中断，缺少该批新包的持久回执", step="请检查设备后重试安装")
    for report in fixed:
        report.update(state="failed", message=batch["step"])
    commit(q, False)


def deliver(q, batch):
    fixing = [q.rows[uid] for uid, answer in batch["done"].items() if answer["as"] == "fixed"]
    if not fixing:
        finish(q, batch, "notRequired")
        return
    if batch.get("isolated"):
        with measure(q.target.root, "writeback", batch=batch["id"]):
            apply_workspace(q, batch)
    batch.update(state="installing", step="本批已答复，正在编译和安装", install="installing")
    for row in fixing:
        row["report"].update(state="building", message=batch["step"])
    commit(q)
    try:
        q.install(fixing)
    except (Problem, OSError, ValueError) as exc:
        # 若启动 ID 已经写入，后续应补同步而非重装，防止重复覆盖正在验收的版本。
        if not all(row["report"]["rounds"][-1]["installID"] for row in fixing):
            batch.update(state="buildFailed", buildFailureID=identifier(), install="failed",
                         failure=str(exc)[:2000], step="构建或安装失败，等待会话处理")
            for row in fixing:
                row["report"].update(state="failed", message=batch["step"])
            commit(q)
            return
        batch["syncWarning"] = str(exc)[:300]
    batch["installID"] = fixing[0]["report"]["rounds"][-1]["installID"]
    finish(q, batch, "installed")


def result(q, batch):
    state = batch["state"]
    data = dict(state=state, send_id=batch["id"], install=batch.get("install", "pending"),
                line=batch["step"], completed=list(batch["done"]))
    if state == "buildFailed":
        data.update(buildFailureID=batch["buildFailureID"], diagnostics=batch["failure"],
                    projectPath=str(editor_root(q.target.c)))
    if state == "closed":
        data.update(installID=batch.get("installID"), modified=batch.get("modified", []))
        data["line"] = {"notRequired": "本批已答复，无需重装", "installed": "新包已安装并收到启动回执",
                        "waived": "本次已跳过安装，尚未验证修复"}[batch["install"]]
        if batch.get("nextSend"):
            data["nextSend"] = batch["nextSend"]
    return data


def resolve(q, args, session):
    # 请求号的作用域包含所有者和批次。即使上一次响应丢失也不重复写轮次或安装。
    uid = args["id"]
    request = args.get("request_id") or uid
    if not args.get("send_id") and args.get("request_id"):
        matches = [b["id"] for b in q.mcp.get("batches", {}).values()
                   if request in b["requests"] and b["owner"] == session]
        if len(matches) == 1:
            args = dict(args, send_id=matches[0])
    # 最后一条答复可能已关闭批次，只是响应没送到客户端。先核对会话归属，
    # 允许它查询已保存的同一请求。只有新答复才需要下方的活动批次与轮次检查。
    batch = check_owner(q, args, session, False)
    # 省略 send_id 也必须先归一化再落盘，首轮关闭后按 request_id 找回时仍可比较。
    unversioned = not (args.get("send_id") or args.get("revision"))
    args = dict(args, send_id=batch["id"])
    if request in batch["requests"]:
        saved = batch["requests"][request]
        if saved != args:
            raise Refused("invalidReply", "请求号已被其他答复使用", True)
        return dict(result(q, batch), replay=True, saved=True)
    check_owner(q, args, session)
    if unversioned and batch["revisions"][uid] > 1:
        raise Refused("revisionChanged", "第二轮起须提供 send_id 或 revision，防止旧答复误提交")
    if uid in batch["done"] or batch["state"] != "working":
        raise Refused("sendClosed", "该条已经答复")
    if "copy_folder" in args and Path(args["copy_folder"]).resolve() != editor_root(q.target.c):
        raise Refused("invalidPaths", "请将修改放在指定的工程副本中", True)
    kind, note = args["as"], args["note"].strip()
    row = q.rows[uid]
    if row["ticket"]["kind"] == "ask" and kind == "fixed":
        raise Refused("invalidReply", "提问不能声明代码修复", True)
    files = paths(q, batch, args)
    last = len(batch["done"])+1 == len(batch["revisions"])
    # 即使最后一条只是提问，也要再读一次磁盘。前面已答复的修复可能在此期间被撤销。
    modified = changes(q, batch) if last or kind == "fixed" else []
    proven = {p for step in batch["steps"] if step["id"] == uid for p in step["files"]}
    if kind == "fixed" and (not modified or any(p not in modified for p in files)):
        raise Refused("invalidEvidence", "未找到本轮声明的实际代码差异，请检查工程副本", True)
    if last:
        verify_final(modified, [*batch["done"].values(), args])
    r = row["report"]
    reply = dict(number=batch["revisions"][uid], request=row.pop("pending", row["ticket"]["note"]),
                 reply=note, result=kind, installID="", sendID=batch["id"],
                 evidence="verified" if proven.intersection(modified) else "unproven")
    for key in ("summary", "changes", "check", "files"):
        if key in args:
            reply[key] = args[key]
    r["rounds"].append(reply)
    r.update(state="building" if kind == "fixed" else "answered",
             message="已修改，等待本批全部答复" if kind == "fixed" else "已收到答复")
    batch["done"][uid] = args
    batch["requests"][request] = args
    if last:
        batch["modified"] = modified
        deliver(q, batch)
    else:
        commit(q)
    return dict(result(q, batch), saved=True, evidence=reply["evidence"], request_id=request)


def verify_final(modified, replies):
    """关闭混合批次和回修构建都重验布局修改仍存在，避免中途撤销却交付旧代码。"""
    # 这里最多能证明文件有变化。若 A、B 都改了同一文件，只保留 B 的修改也能满足
    # 文件级检查，所以安装后仍需对 A、B 各自复拍。
    fixed = [a for a in replies if a["as"] == "fixed"]
    if bool(modified) != bool(fixed) or any(file not in modified for a in fixed for file in a.get("files", [])):
        raise Refused("invalidEvidence", "最终源码与本批答复不一致，请核对是否撤销了修复", True)
