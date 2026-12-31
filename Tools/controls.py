"""查询、会话管理与用户验收。所有控制操作先核验目标，再执行一次。"""
import hashlib
import json
import time

import common
from common import Problem, command, valid_id
from inbox import bind, describe, illustrate, pick, release, send_data
import management
import install_recovery
from ticket_protocol import REVIEWABLE
from sends import (Refused, active, allocate, changes, commit, deliver, finish, notify_bound,
                   pending, require_command, result, verify_final)
from workflow import decide


def expected_for(q, rows, action, comment, session):
    """将决定绑定到具体项目、请求、轮次与状态。点击确认前后都必须完全匹配。"""
    items = []
    for row in rows:
        r = row["report"]
        if row.get("archived") or not r["rounds"]:
            raise Refused("revisionChanged", "该条目当前无法验收")
        number = r["rounds"][-1]["number"]
        items.append(dict(id=r["id"], number=number, state=r["state"],
                          installID=r["rounds"][-1]["installID"]))
    snapshot = dict(project=q.target.root.name, session=session, action=action, comment=comment, items=items)
    # 用于发现客户端误替换字段，不作为本人确认凭证。验收仍须交互式确认。
    snapshot["digest"] = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return snapshot


def review(q, op, a, session):
    """验收由人完成。重开只追加下一轮要求，不可改写之前已接受的结果。"""
    preview = op == "review_preview"
    expected = a.get("expected", {})
    if not preview:
        require_command(a)
        if not isinstance(expected.get("items"), list) or not all(
                isinstance(i, dict) and valid_id(i.get("id")) for i in expected["items"]):
            raise Refused("revisionChanged", "缺少有效预览，请刷新")
    ids = a.get("ids") or ([a["id"]] if a.get("id") else [])
    if not ids:
        ids = ([r["report"]["id"] for r in q.rows.values() if not r.get("archived")
                and r["report"]["state"] in REVIEWABLE] if preview else
               [i["id"] for i in expected["items"]])
    rows = pick(q, {"ids": ids})
    action = a.get("action", expected.get("action", "accept"))
    comment = a.get("comment", expected.get("comment", ""))
    if action not in ("accept", "return", "reopen") or not isinstance(comment, str):
        raise Refused("invalidArguments", "操作不正确")
    if action != "accept" and not 0 < len(comment.strip()) <= len(comment) <= 2000:
        raise Refused("invalidArguments", "请写明本轮的补充要求", True)
    current = expected_for(q, rows, action, comment, session)
    for part in current["items"]:
        allowed = ("accepted",) if action == "reopen" else REVIEWABLE
        if part["state"] not in allowed or a.get("number", part["number"]) != part["number"]:
            raise Refused("revisionChanged", "当前状态或轮次已变化，请刷新")
    if preview:
        data, imgs = illustrate(q, rows, True)
        line = ("重开将保留原决定并追加新要求，仅在本人明确要求后继续。" if action == "reopen" else
                "请先查看本轮画面。本人可在手机、Mac 工作台或本地确认窗口中作决定。")
        return dict(data, expected=current, state="preview", line=line), imgs
    if (current != expected or any(type(i.get("number")) is not int for i in expected["items"])):
        raise Refused("revisionChanged", "预览已失效，未写入任何决定")
    if q.mcp.get("bound") not in (None, "", session):
        raise Refused("boundToOtherSession", "请从当前工程绑定的对话操作")
    if action == "reopen":
        # 只对已完成条目开启新的待处理请求。用户上次的手机决定与全部图片永久保留。
        for row in rows:
            row["pending"] = comment.strip()
            row["report"].update(state="sent", message="已按本人要求重开，等待处理新一轮")
    else:
        # MCP 客户端不能通过传入布尔参数完成验收。用户必须直接操作本机确认面板。
        # 等待人的过程会释放写锁，回到事务中重新比对 expected，阻止跨轮写入。
        raise ApprovalRequired(current, rows)
    record_review(q, current, "command")
    return dict(state="reopened", line="原决定已保留，已追加新一轮要求"), []


class ApprovalRequired(Exception):
    def __init__(self, expected, rows):
        self.expected = expected
        self.titles = [row["ticket"]["note"][:160] for row in rows]


def record_review(q, expected, source):
    q.mcp.setdefault("decisions", []).append(dict(expected=expected, at=time.time(), source=source))
    commit(q)


def confirm_review(request, session):
    """独立本机确认对话框。无 GUI、用户取消、当前轮已变化时均不修改验收结果。"""
    expected = request.expected
    helper = common.ROOT / ".build/LoopLabConfirm"
    action = "接受并关闭" if expected["action"] == "accept" else "退回并附上意见"
    message = f"请核对 {len(request.titles)} 条标注是否要{action}。\n" + "\n".join(request.titles)
    if expected["comment"]:
        message += "\n补充意见：" + expected["comment"]
    try:
        confirmed = command([helper], stdin=message.encode(), timeout=100) == "confirmed"
    except (Problem, OSError):
        confirmed = False
    if not confirmed:
        raise Refused("confirmationUnanswered", "未收到本人确认，请在手机或 Mac 工作台决定")
    with common.exclusive(wait=5):
        from target import Target
        from workflow import Queue
        q = Queue(Target(common.selection()))
        if q.target.root.name != expected["project"]:
            raise Refused("revisionChanged", "确认过程中已切换项目")
        if q.mcp.get("bound") not in (None, "", session):
            raise Refused("boundToOtherSession", "确认过程中已更换当前会话")
        q.sync()
        rows = pick(q, {"ids": [i["id"] for i in expected["items"]]})
        if expected_for(q, rows, expected["action"], expected["comment"], session) != expected:
            raise Refused("revisionChanged", "等待确认时轮次已变化")
        for row, item in zip(rows, expected["items"]):
            decide(row, expected["action"], item["number"], expected["comment"])
        record_review(q, expected, "native")
    return dict(state="decided", line="已记录本人的决定"), []


def control(q, op, a, session):
    if op in ("review_preview", "review_decide"):
        return review(q, op, a, session)
    return manage_send(q, op, a, session), []


def manage_send(q, op, a, session):
    if op == "conversations":
        action = a.get("action", "list")
        if action == "release":
            require_command(a)
            return release(q, session)
        if action == "bind":
            require_command(a)
            bind(q, session, a.get("auto_wake"))
        info = send_data(q, session, a)
        return dict(info, line="当前项目已绑定会话" if info["bound"] else "当前项目未绑定",
                    session=q.mcp.get("bound", ""))
    if op == "history":
        if a.get("show") == "schemes":
            from target import container_flag, project_file
            # 同一目录的工作区和项目可能有不同 Scheme。使用登记时的容器，发现时不自动更新依赖。
            container = project_file(q.target.c)
            flag = container_flag(container)
            output = command(["xcodebuild", "-list", "-json", flag, container,
                              "-skipPackageUpdates", "-disableAutomaticPackageResolution"], timeout=120)
            # xcodebuild 的 JSON 顶层键与所选参数一致。格式异常不应伪装为「没有可用方案」。
            try:
                schemes = json.loads(output)[flag.removeprefix("-")]["schemes"]
            except (ValueError, KeyError, TypeError) as exc:
                raise Problem("无法读取当前 Xcode 容器的 Scheme 列表") from exc
            if not isinstance(schemes, list) or not all(isinstance(item, str) and item for item in schemes):
                raise Problem("当前 Xcode 容器的 Scheme 列表格式不正确")
            return dict(state="schemes", schemes=schemes, line="当前工程方案")
        rows = pick(q, a) if a.get("id") else list(q.rows.values())
        rows = sorted((r for r in rows if "archived" not in a or
                       a["archived"] == bool(r.get("archived"))),key=lambda i:-i["ticket"]["created"])
        return dict(state="history", items=[describe(r) for r in rows[:min(100,a.get("limit",50))]],
                    line="保留各轮要求和答复")
    require_command(a)
    if op == "archive":
        rows = pick(q, a)
        archive = a["action"] == "archive"
        # 草稿没有本地副本就不能恢复，故只隐藏，不删除任何协议文件。
        # 草稿在隐藏期间仍可能从手机发送。恢复只解除本地隐藏，不能因为状态
        # 已变成 sent 而永久阻塞这条新要求，之后仍通过正常的认领流程处理。
        if archive and any(row.get("mcpSend") or row.get("pendingSubmission") or row["report"]["state"] not in ("accepted", "draft", "answered", "unverified")
                           for row in rows):
            raise Refused("busy", "未完成的修复须先处理或停止")
        for row in rows:
            row["archived"] = archive
        commit(q, False)
        return dict(state="archived" if archive else "restored", line="已归档" if archive else "已恢复")
    if q.mcp.get("bound") not in (None, "", session):
        raise Refused("boundToOtherSession", "请从已绑定的会话操作")
    if op == "install":
        return install(q, a, session)
    if op == "send_control":
        return send_control(q, a, session)
    raise Refused("invalidArguments", "请检查操作名")


def install(q, a, session):
    """正常安装和失败重试共用同一验证路径。跳过只关闭安装债务，不能伪造成功。"""
    batch = active(q)
    if not batch:
        if a.get("send_id") or a["action"] != "start":
            raise Refused("noOpenSend", "当前没有需要安装的批次")
        q.install([])
        return dict(state="installed", install="installed", line="已收到新包的启动回执",
                    installID=common.read(q.target.root/"installed.json")["id"])
    if batch["id"] != a.get("send_id", batch["id"]) or batch["owner"] != session:
        raise Refused("otherSession", "该批次不属于本次请求")
    if batch["state"] != "buildFailed":
        raise Refused("busy", "当前批次还未到安装阶段")
    if a["action"] == "waive":
        for uid, reply in batch["done"].items():
            if reply["as"] == "fixed":
                row = q.rows[uid]
                row["report"]["rounds"][-1]["result"] = "waived"
                row["report"].update(state="answered", message="已按本人要求跳过安装，修复尚未验证")
        q.data.pop("pendingInstall", None)
        finish(q, batch, "waived")
    elif install_recovery.before_retry(q):
        return result(q, batch)
    else:
        batch["modified"] = changes(q, batch)
        verify_final(batch["modified"], batch["done"].values())
        deliver(q, batch)
    return result(q, batch)


def send_control(q, a, session):
    """同一批次保留已答条目。暂停不会回滚用户目录，恢复只交付未答部分。"""
    op = a["action"]
    batch = active(q)
    if op == "send":
        rows = pick(q, a) if a.get("id") or a.get("ids") else [
            row for row in q.rows.values() if row["report"]["state"] == "draft" and not row.get("archived")]
        if not rows or any(i.get("archived") or i.get("pendingSubmission") or i["report"]["state"] != "draft" for i in rows):
            raise Refused("revisionChanged", "请选择尚未发送的有效草稿")
        for row in rows:
            row["report"].update(state="sent", message="等待会话领取")
        if not batch:
            batch = allocate(q, [i["ticket"]["id"] for i in rows])
            commit(q)
            return result(q, batch)
        commit(q)
        return dict(state="pending", line="已加入下一批，不更改当前批次")
    sid = a.get("send_id") or q.mcp.get("active")
    target = q.mcp.get("batches", {}).get(sid)
    if not target:
        raise Refused("noOpenSend", "未找到可操作的批次")
    if target.get("cancelled") or target.get("state") == "stopping":
        raise Refused("stopped", "该批已撤销或正在停止，不能重新接管")
    if target["owner"] not in ("", session):
        raise Refused("otherSession", "请从领取该批次的会话操作")
    if op == "retry" and target["state"] == "stopped" and not batch:
        if any(i not in q.rows or q.rows[i].get("mcpSend") != sid or q.rows[i].get("archived")
               for i in target["revisions"]):
            raise Refused("revisionChanged", "已暂停的批次已失效")
        q.mcp["active"] = sid
        batch = target
    if target is not batch:
        raise Refused("sendClosed", "此批次已结束")
    if op == "retry" and batch["state"] == "buildFailed":
        return install(q, dict(a, action="start"), session)
    if batch["state"] in ("installing", "buildFailed"):
        raise Refused("busy", "请先重试或明确跳过待安装的结果")
    if op == "transfer":
        if a.get("agent", "codex") != "codex" or not valid_id(a.get("to_session")):
            raise Refused("invalidArguments", "请指定有效的 Codex 线程")
        if a["to_session"] == session:
            raise Refused("invalidArguments", "当前对话已持有本次请求")
        # 只改变接收者，不启动其他 Agent 或把截图发送给外部服务。
        batch.setdefault("previous", []).append(session)
        q.mcp.update(bound=a["to_session"], autoWake=False, native=False)
    elif op == "release":
        q.mcp.update(bound="", autoWake=False, native=False)
    stopped = op == "stop"
    if stopped:
        q.mcp.pop("active", None)
    batch.update(state="stopped" if stopped else "queued", owner="",
                 step="本人已停止处理" if stopped else "等待会话重新领取")
    for uid in batch["revisions"]:
        if uid in batch["done"]:
            continue
        row = q.rows[uid]
        row["mcpSend"] = sid
        row["report"].update(state="sent", message=batch["step"])
    commit(q)
    return result(q, batch)
