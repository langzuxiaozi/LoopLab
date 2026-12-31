"""MCP 业务路由。读操作不认领，长轮询不持锁，只有显式领取才进入工作状态。"""
import os
import time

import common
import install_recovery
from ticket_protocol import TERMINAL
import management
import observations
from common import read, selection, valid_id
from sends import (Refused, active, allocate, check_owner, commit, deliver,
                   pending, progress, require_command, resolve, result, take, changes, verify_final, recover_install,
                   source_locations)
from target import Target
from target_scope import editor_root
from workflow import PeerBusy, Queue, require_peer_idle

ADMIN = {"devices", "device_select", "app_add", "app_manage", "settings", "agent", "doctor", "storage"}


def send_data(q, session, args):
    """只取持久化快照。锁内构建时仍可查询，不处理任何手机决定或延长会话。"""
    m = q.mcp
    sid = args.get("send_id") or m.get("active") or m.get("last")
    batch = m.get("batches", {}).get(sid)
    if args.get("send_id") and not batch:
        return dict(state="sendGone", line="找不到指定批次")
    state = batch["state"] if batch else "empty"
    if not args.get("send_id") and not m.get("active") and pending(q):
        state, sid, batch = "pending", None, None
    counts = {}
    for row in q.rows.values():
        key = "archived" if row.get("archived") else row["report"]["state"]
        counts[key] = counts.get(key, 0)+1
    data = dict(state=state, line=f"已发送 {len(pending(q))} 条，已验收 {counts.get('accepted',0)} 条",
                counts=counts, bundle=q.target.bundle, platform=q.target.c["platform"],
                bound=bool(m.get("bound")), thisSession=m.get("bound") == session,
                autoWake=bool(m.get("autoWake")), native=bool(m.get("native")),
                syncError=m.get("syncError"), send_id=sid,
                installation=read(q.target.root / "installed.json", {}).get("id"))
    if batch:
        data.update(owned=batch["owner"] == session, step=batch["step"], notice=batch.get("notice"),
                    install=batch.get("install"), completed=list(batch["done"]))
        if state == "buildFailed":
            data.update(result(q, batch))
    return data


def pick(q, args):
    ids = args.get("ids") or ([args["id"]] if args.get("id") else [])
    if not ids or len(set(ids)) != len(ids) or any(uid not in q.rows for uid in ids):
        raise Refused("invalidArguments", "请指定当前应用中存在且不重复的标注")
    return [q.rows[uid] for uid in ids]


def describe(row):
    t, r = row["ticket"], row["report"]
    return dict(id=t["id"], note=t["note"], kind=t["kind"], request=row.get("pending", t["note"]),
                state=r["state"], message=r["message"], context=t["context"], screen=t["screen"],
                region=t["rect"], rounds=r["rounds"], archived=bool(row.get("archived")),
                revision=len(r["rounds"])+(r["state"] in ("draft","sent","working")))


def illustrate(q, rows, full=False, locations=None):
    """首选每条的裁图，剩余配额附上前两次结果。指明图片归属，忽略缺失附件。"""
    images, labels, missing = [], [], []
    def add(row, suffix, role):
        uid = row["ticket"]["id"]
        path = q.target.local / (uid+suffix)
        if not path.is_file() or path.is_symlink() or len(images) >= 8:
            missing.append(dict(id=uid, role=role))
            return
        images.append(path)
        labels.append(dict(id=uid, role=role, index=len(images)))
    for row in rows:
        add(row, ".crop.png", "crop")
    for row in rows:
        if full:
            add(row, ".png", "screen")
            add(row, ".base.png", "before")
        for r in [r for r in row["report"]["rounds"] if r.get("installID")][-2:][::-1]:
            add(row, f".{r['number']}.after.png", f"after-{r['number']}")
    items = [describe(row) for row in rows]
    if locations is not None:
        # 仅 next 和 show 附带源码线索。预览验收与历史列表无须读取或披露工程文件信息。
        for row, item in zip(rows, items):
            item.update(observations.permitted(q.target.c, row["ticket"]))
            item.update(elements=row["ticket"].get("elements", []), sourceLocations=locations[item["id"]])
    return dict(items=items, attachments=labels, missing=missing), images


def bind(q, session, auto=None):
    if q.mcp.get("bound") not in (None, "", session):
        raise Refused("boundToOtherSession", "该工程已绑定另一对话，不能自动接管")
    if auto and not valid_id(session):
        raise Refused("invalidArguments", "自动唤醒需要可靠的 Codex 线程 ID")
    # 一条线程一次只分配给一份工程。切换前先确认旧批次没有工作未完成。
    for entry in management.apps():
        if entry["config"] == q.target.c:
            continue
        old = Queue(Target(entry["config"]))
        if old.mcp.get("bound") == session:
            if active(old):
                raise Refused("siblingBusy", "请先完成此会话已领取的批次")
            old.mcp.update(bound="", autoWake=False)
            commit(old, False)
    q.mcp["bound"] = session
    if auto is not None:
        q.mcp["autoWake"] = auto
    commit(q, False)


def release(q, session):
    if q.mcp.get("bound") not in (session, None, ""):
        raise Refused("assignedElsewhere", "当前项目属于另一对话")
    if active(q):
        raise Refused("busy", "请先完成或停止当前批次")
    q.mcp.update(bound="", autoWake=False, native=False)
    commit(q, False)
    return dict(state="released", line="已解除本对话的工程绑定")


def claim(q, a, session):
    m, prefs = q.mcp, management.preferences()
    if any(a.get(key) for key in ("unassign", "take_over", "start_from_pending")):
        require_command(a)
    if a.get("unassign"):
        return release(q, session), []
    if not prefs["connected"] or prefs["agent"] != "codex":
        raise Refused("otherAgentChosen", "当前项目未启用 Codex")
    sid = a.get("send_id")
    batch = active(q)
    # 例如首批通知迟到时，第二批可能已经在排队。带编号的领取只能回看指定批次，
    # 若继续向下执行，就可能把第二批的标注交给处理首批的会话。
    if sid and (not batch or batch["id"] != sid):
        if sid not in m.get("batches", {}):
            return dict(state="sendGone", line="原批次已不可用"), []
        return result(q, check_owner(q, a, session, False)), []
    if batch and batch["state"] == "stopping":
        raise Refused("stopped", "正在等待本批执行结束")
    takeover = a.get("take_over", False)
    if batch and session in batch.get("previous", []) and batch["owner"] != session and not takeover:
        raise Refused("handedOver", "原会话已不再持有该批次")
    if m.get("bound") not in (session, None, "") and not takeover:
        raise Refused("boundToOtherSession", "项目已由其他对话负责")
    if batch and batch["owner"] and batch["owner"] != session and not takeover:
        raise Refused("busy", "另一会话正在处理这一批次")
    if a.get("build_fixed"):
        # 同一批可能连续构建失败。用本次失败编号排除迟到的重试。修完编译错误后
        # 再检查一次差异，防止答复中列出的文件已被整个还原，仍沿用旧结果交付。
        if (not sid or not batch or batch["state"] != "buildFailed" or batch["owner"] != session
                or a["build_fixed"] != batch.get("buildFailureID")):
            raise Refused("revisionChanged", "构建失败记录已经变化")
        if install_recovery.before_retry(q):
            return result(q, batch), []
        batch["modified"] = changes(q, batch)
        verify_final(batch["modified"], batch["done"].values())
        deliver(q, batch)
        return result(q, batch), []
    if batch and batch["state"] in ("buildFailed", "installing"):
        return result(q, batch), []
    if any(row["report"]["state"] == "waiting" for row in q.rows.values()):
        return dict(state="installing", line="请先返回原页面完成上一轮复拍"), []
    if takeover:
        m.update(bound="", autoWake=False)
    if prefs["reuse_conversation"] and (a.get("from_command") or takeover):
        bind(q, session)
    if not batch:
        drafts = [i for i in q.rows.values() if not i.get("archived") and i["report"]["state"] == "draft"]
        if a.get("start_from_pending"):
            for item in drafts:
                if item.get("pendingSubmission"):
                    continue
                item["report"].update(state="sent", message="已由本人请求发送")
        ids = pending(q)
        if not ids:
            return dict(state="unsent" if drafts else "empty", assigned=m.get("bound")==session,
                        line="手机还有未发送的草稿" if drafts else "没有已发送的标注"), []
        batch = allocate(q, ids)
    rows = [q.rows[uid] for uid in batch["revisions"] if uid not in batch["done"]]
    if batch["owner"] != session:
        locations = take(q, batch, session, takeover)
    else:
        # 同一会话重连时可能已经改过源码。只在实际返回的位置变化时更新本地审计，不再推送手机。
        locations = source_locations(q, rows)
        saved = batch.setdefault("sourceLocations", {})
        if any(saved.get(uid) != values for uid, values in locations.items()):
            saved.update(locations)
            commit(q, False)
    data, images = illustrate(q, rows, locations=locations)
    data.update(state="next", send_id=batch["id"], bundle=q.target.bundle,
                assigned=m.get("bound")==session, projectPath=str(editor_root(q.target.c)),
                replyLanguage=prefs["reply_language"], line=f"已领取 {len(rows)} 条，按本轮 request 处理")
    return data, images


def route(q, op, a, session):
    if op == "inbox_next":
        return claim(q, a, session)
    if op == "inbox_progress":
        return progress(q, a, session), []
    if op == "inbox_resolve":
        return resolve(q, a, session), []
    if op == "inbox_sync":
        q.sync()
        return send_data(q, session, a), []
    if op == "inbox_show":
        rows = pick(q, a)
        out, imgs = illustrate(q, rows, a.get("include_screenshot"), locations=source_locations(q, rows))
        return dict(out, state="shown", line="已读取标注与可用图片"), imgs
    if op == "inbox_pending":
        rows = [i for i in q.rows.values() if not i.get("archived") and i["report"]["state"] not in TERMINAL]
        if a.get("id"):
            rows = [i for i in rows if i["ticket"]["id"] == a["id"]]
        if a.get("send_id"):
            ids = q.mcp.get("batches", {}).get(a["send_id"], {}).get("revisions", {})
            rows = [i for i in rows if i["ticket"]["id"] in ids]
        return dict(state="pending" if rows else "empty", items=[describe(i) for i in rows],
                    line=f"共 {len(rows)} 条未完成"), []
    from controls import control
    return control(q, op, a, session)


def dispatch(name, args, session):
    """锁冲突只做有界等待，避免桌面轮询抢走写机会。status 只观察，不隐式同步。"""
    op = name.removeprefix("quare_")
    try:
        if op == "status":
            deadline = time.monotonic()+args.get("wait_seconds", 0)
            first = None
            while True:
                entries = management.matches(args.get("bundle", ""))
                if len(entries) != 1:
                    return dict(state="chooseApp", line="请先选择唯一的项目"), []
                target = Target(entries[0]["config"])
                scope = os.environ.get("LOOPLAB_NATIVE_SCOPE")
                if scope and scope != target.root.name:
                    raise Refused("scopeChanged", "专用线程的项目范围已变化")
                data = send_data(Queue(target), session, args)
                if first is None:
                    first = data
                if data != first or time.monotonic() >= deadline:
                    return data, []
                time.sleep(min(0.4, max(0,deadline-time.monotonic())))
        from controls import ApprovalRequired, confirm_review
        try:
            return locked_dispatch(name, op, args, session)
        except ApprovalRequired as request:
            # 异常退出 locked_dispatch 时已经释放写锁。若弹窗一直持锁，手机端决定
            # 就无法同步过来。确认后还需重新加锁，对照窗口打开时的快照再执行。
            return confirm_review(request, session)
    except Refused as exc:
        return dict(state=exc.code, code=exc.code, line=str(exc), retryable=exc.retry), []
    except PeerBusy as exc:
        return dict(state="siblingBusy", code="siblingBusy", line=str(exc), retryable=True), []


def locked_dispatch(name, op, args, session):
    """仅在这里执行有副作用的 MCP 调用。等待人工确认或状态变化须在锁外。"""
    with common.exclusive(wait=5):
        c = selection()
        q = Queue(Target(c)) if c.get("bundle") else None
        if op in ADMIN:
            return management.manage(name, args, session, q), []
        entries = management.matches(args.get("bundle", ""))
        if len(entries) != 1:
            return dict(state="chooseApp", choices=[e["name"] for e in entries],
                        line="请按名称选择一个已登记的工程"), []
        if not entries[0]["selected"]:
            raise Refused("chooseApp", "请先明确切换工作台所选项目")
        scope = os.environ.get("LOOPLAB_NATIVE_SCOPE")
        if scope:
            # 原生服务的工作目录来自启动时核对过的配置。即使同一 App 切换了设备、
            # 路径或开发团队，旧线程也不能在新工程上认领或修改数据。
            if (not q or scope != q.target.root.name or not q.mcp.get("native")
                    or q.mcp.get("bound") != session or not q.mcp.get("autoWake")):
                raise Refused("scopeChanged", "专用线程的绑定或目标已变化")
            batch = active(q)
            if op == "inbox_show":
                if not batch or batch["owner"] != session or args.get("id") not in batch["revisions"]:
                    raise Refused("notClaimed", "只能查看本批已领取的标注")
            elif (not batch or batch["id"] != args.get("send_id")
                  or not batch.get("nativeAttempt")):
                # 收尾后允许重放本会话原请求以取回安装回执，不能重新领取历史批次。
                saved = q.mcp.get("batches", {}).get(args.get("send_id"), {})
                if not (op == "inbox_resolve" and saved.get("state") == "closed"
                        and saved.get("owner") == session and saved.get("nativeAttempt")):
                    raise Refused("notClaimed", "该批次未被当前原生线程调度")
        elif q and q.mcp.get("native") and op in ("inbox_next","inbox_progress","inbox_resolve"):
            raise Refused("boundToOtherSession", "请先在工作台停止专用线程，再切换处理方式")
        # 领取、主动发批和重启旧批次均可能取得后续写入权。先核对再恢复安装或改变任务归属，
        # 保留只读查询、解除绑定及本人停止批次的出口。
        if ((op == "inbox_next" and not args.get("unassign"))
                or (op == "send_control" and args.get("action") in ("send", "retry"))
                or (op == "install" and args.get("action") == "start")):
            require_peer_idle(q.target.c)
        if op in ("inbox_next", "inbox_sync", "send_control", "install", "inbox_resolve"):
            recover_install(q)
        return route(q, op, args, session)
