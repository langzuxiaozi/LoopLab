"""原生线程调度器。队列是唯一的任务来源，Codex 进程不接收任意的手机文本命令。"""
import contextlib
import fcntl
import os
import time

import common
import management
from common import ROOT, Problem, exclusive, read, save, selection, valid_id
from native_rpc import NativeRPC, TOOLS, RULES, rules_for
import hashlib
from sends import active, commit, recover_install
from target import Target
import workflow
from workflow import Queue


class Stopped(Problem):
    """授权或工程发生变化时，旧服务必须退出，不能跟着新的项目选择自动迁移。"""


def selected():
    c = selection()
    # 老配置只含六个字段，保留原始字典计算存储键。新配置必须完整指定
    # 容器、Target 和源码根，避免字段丢失后将工作目录静默扩大到整个工程。
    required = ("project","scheme","bundle","team","device")
    scope = ("container","target","sourceRoot")
    if any(key in c for key in scope):
        required += scope
    if c.get("platform") != "device" or any(not isinstance(c.get(k),str) or not c[k].strip() for k in required):
        raise Stopped("请先配置完整的开发工程、真机和签名团队")
    common.edit_root(c)
    t = Target(c)
    installation(t)
    return t


def installation(t):
    """只认可所选设备回传并由 confirm_boot 归档的启动记录。单独的构建或安装意图不算成功。"""
    receipt = read(t.root/"installed.json",{})
    uid = receipt.get("id") if isinstance(receipt,dict) else None
    # 新的安装尝试覆盖了旧版本后可能还没打开，旧版本的回执不能为它背书。
    attempt = read(t.root/"attempt.json",receipt)
    ready = t.local/"ready.txt"
    if (not valid_id(uid) or attempt != receipt or receipt.get("target") != t.udid or receipt.get("bundle") != t.bundle
            or read(t.root/"receipts"/(uid+".json"),{}) != receipt
            or not ready.is_file() or ready.is_symlink() or ready.read_text().strip() != uid):
        raise Stopped("请先在所选团队和真机验证开发副本")
    return uid


@contextlib.contextmanager
def only_worker(target):
    # 与收件箱短时文件锁分离。只防同一项目重复启动监听器，不阻止 MCP 在另一个进程领取。
    with (target.root/"native-worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Stopped("项目已有正在运行的专用服务") from error
        yield


def current(target, thread):
    if selection() != target.c:
        raise Stopped("项目、设备或签名已变化，已停止监听")
    queue = Queue(target)
    m = queue.mcp
    if not (m.get("native") and m.get("bound")==thread and m.get("autoWake")):
        raise Stopped("专用绑定已解除，已停止监听")
    return queue


def attach(target, thread, caller):
    """首次启用须由原绑定者明确发起。新线程自检后单次写入归属，不留下抢单空窗。"""
    if not valid_id(thread) or selection()!=target.c:
        raise Stopped("专用线程或项目已变化")
    q = Queue(target)
    if active(q) or any(i["report"]["state"]=="waiting" for i in q.rows.values()):
        raise Stopped("仍有在途批次或尚未复拍的任务")
    if q.mcp.get("bound") not in ("",None,thread,caller):
        raise Stopped("当前工程属于其他线程，未接管")
    q.mcp.update(bound=thread,autoWake=True,native=True)
    commit(q,False)


def reserve(queue):
    """只有全新的冻结批次才具备自动投递资格。在调用 turn/start 前提交意图。
    若在写入和确认之间异常退出，宁可要求核对，也不能依据超时自动重复发起一次付费调用。
    """
    b = active(queue)
    if (not b or b["state"]!="queued" or b.get("owner") or b.get("nativeAttempt")
            or b.get("notice") not in (None,"waitingForNative")
            or any(i["report"]["state"]=="waiting" for i in queue.rows.values())):
        return None
    for uid,n in b["revisions"].items():
        row = queue.rows.get(uid)
        if (not row or row.get("archived") or row["report"]["state"]!="sent"
                or len(row["report"]["rounds"])+1!=n):
            raise Stopped("发送时的轮次已变化，已停止投递")
    b.update(nativeAttempt=common.identifier(), notice="nativeStarting", requestedAt=time.time(),
             step="已收到手机发送，正在唤醒专用 Codex 会话")
    commit(queue,False)
    return b["id"], b["nativeAttempt"]


def pending_problem(queue):
    """宕机后仅从本地恢复确定状态。没有最终消息时，禁止悄悄离开队列或消耗重复额度。"""
    batch = active(queue)
    if not batch or not batch.get("nativeAttempt"):
        return ""
    if batch["state"]=="buildFailed":
        return "上次构建失败，保留了修改和答复，请核对构建日志"
    return "上次回合未结束，请核对代码和安装回执，未自动重复投递"


def reset_unclaimed(queue, send):
    """仅恢复已确定失败、未曾领取的原生任务。保留旧调用事件，绝不对超时或已写过代码的回合自动重放。"""
    b=active(queue)
    if (not b or b["id"]!=send or b["state"]!="queued" or b["owner"] or b["done"]
            or b.get("baseline") or b.get("claimed") or not valid_id(b.get("nativeAttempt"))):
        raise Stopped("原批次已变化或已被领取，拒绝重新投递")
    event=read(queue.target.root/"native-events"/(b["nativeAttempt"]+".json"),{})
    if (event.get("approvalDenied") or event.get("result")!="completed" or event.get("thread")!=queue.mcp["bound"]
            or event.get("send")!=send or not event.get("events")
            or any(e.get("tool")!="quare_inbox_next" or e.get("status")!="failed" for e in event["events"])):
        raise Stopped("不能确定此前领取已失败，请检查原生事件")
    b.setdefault("previousAttempts",[]).append(b.pop("nativeAttempt"))
    b["notice"]="waitingForNative"
    commit(queue,False)


def tick(target, thread, process=None):
    with exclusive(wait=3):
        q = current(target,thread)
        recover_install(q)
        q.sync()
        prefs = management.preferences()
        if not (prefs["connected"] and prefs["reuse_conversation"] and prefs["agent"]=="codex"):
            return None
        # 设备同步可能耗时，必须在写入投递意图之前检查 App Server 是否仍可用。
        # 一旦意图落盘则仍按未知结果处理，不能自动重试可能已到达的付费请求。
        if process is not None and process.poll() is not None:
            return None
        return reserve(q)


def health(target, thread, message, ready=True):
    # 系统重新拉起进程后，即使线程没有变化，也不能拿前一个监听器的心跳冒充已连接。
    save(target.root/"native-status.json",dict(at=time.time(),pid=os.getpid(),thread=thread,ready=ready,message=message))


def deliver(server, target, sid, attempt):
    """每轮一条固定任务，记录服务本身的工具事件。只存动作名和状态，不存模型思考或附件副本。"""
    # 同一批 sid 在确认领取失败后可能再次投递。attempt 在本地发起请求前就已生成，
    # turn 要等服务响应才知道。按 attempt 保存记录，才能在响应丢失时追查这次投递。
    def trace(event):
        if event[0]=="mcp" and event[-1]==turn and event[1] in TOOLS:
            audit["events"].append(dict(tool=event[1],status=event[2],at=time.time()))
        elif event[0]=="edit" and event[-1]==turn:
            audit["events"].append(dict(edit=event[1],at=time.time()))
        elif event[0]=="approval":
            audit["approvalDenied"]=True
            audit["approvalMethod"]=event[1]
        elif event[0]=="end" and event[1]==turn:
            audit["result"]=event[2]
        else:
            return
        save(file,audit)
        health(target,server.thread,"专用 Codex 正在处理手机标注")
    file = target.root/"native-events"/(attempt+".json")
    audit = dict(send=sid,attempt=attempt,thread=server.thread,events=[],start=time.time())
    save(file,audit)
    # 标注的文本、图片由领取成功后的 MCP 结果提供，不能拼成系统命令或唤醒指令。
    turn = server.begin("处理手机已发送的 LoopLab 批次。请用原生 quare_inbox_next 领取且仅处理 send_id="+sid,attempt)
    audit["turn"]=turn
    save(file,audit)
    # turn 运行时外层监听循环暂停。每秒读一次工作台决定，手机沿用较慢的增量同步。
    # 不持锁等待模型或 RPC，避免阻塞同批进度、领取及答复。
    next_pull = time.monotonic()+4
    last_snapshot = None
    def should_stop():
        nonlocal next_pull, last_snapshot
        try:
            # 队列总是原子替换。空闲期间只查文件身份，无需每秒拿锁并解析所有历史记录。
            stat = (target.root / "queue.json").stat()
            snapshot = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if last_snapshot == snapshot and time.monotonic() < next_pull:
                return False
            with exclusive(wait=0):
                q = current(target, server.thread)
                last_snapshot = snapshot
                b = q.mcp.get("batches", {}).get(sid, {})
                if b.get("nativeAttempt") != attempt:
                    return False
                if b.get("state") in ("queued", "working") and time.monotonic() >= next_pull:
                    try:
                        q.sync(notify=False)
                    finally:
                        next_pull = time.monotonic()+4
                return bool(b.get("cancelled") or b.get("state") == "stopping")
        except Stopped:
            raise
        except (Problem, OSError):
            # 同步锁竞争或设备离线时不假设已停止，下次再核对。
            return False
    server.complete(turn, on_event=trace, should_stop=should_stop)
    with exclusive(wait=10):
        q = current(target,server.thread)
        b = q.mcp["batches"].get(sid,{})
        if b.get("nativeAttempt")!=attempt:
            raise Stopped("当前批次已换手，忽略旧回执")
        if b.get("cancelled"):
            return
        if b.get("state") == "stopping" and audit.get("result") in ("interrupted", "completed", "failed"):
            workflow.recycle.finish_stop(q, b)
            commit(q)
            return
        # 只允许本机登记工程自动补一次已证实失败的领取。挂起、拒绝、已领取或有编辑的一律停止。
        if b.get("state")=="queued" and not b.get("previousAttempts"):
            from target_scope import policy
            registration = policy(target.c)
            if registration and not registration.get("sourceOnly"):
                reset_unclaimed(q,sid)
                return
        if b.get("state")!="closed" or b.get("owner")!=server.thread:
            raise Stopped("Codex 已返回，但批次未关闭，请检查专用服务记录，未重复派发")
        # 线程可能正常结束却只返回了一段文字。除了本地批次确已交付，还要核对
        # 这一回合实际完成过领取与答复，避免把别的回合留下的结果算到这次投递上。
        tools = {e.get("tool") for e in audit["events"] if e.get("status")=="completed"}
        if not {"quare_inbox_next","quare_inbox_resolve"}.issubset(tools):
            raise Stopped("缺少原生领取或提交事件，请核对本批运行记录")
        b.update(notice="nativeCompleted", nativeFinished=time.time())
        commit(q,False)


def verify(server, target, previous):
    thread = server.connect(target,previous)
    info = server.inventory()
    if info.get("runtimeStatus")!="connected" or set(info.get("tools",{}))!=set(TOOLS):
        raise Stopped("原生 MCP 工具发现失败，请检查项目级配置")
    status = server.status()
    if (status.get("bundle")!=target.bundle or status.get("platform")!="device" or status.get("code")
            or status.get("installation")!=installation(target) or selection()!=target.c):
        raise Stopped("原生 MCP 的只读自检未通过")
    return thread


def revision(config=None):
    """启动前和恢复时用同一规则核对已授权的专用指令。"""
    return hashlib.sha256(rules_for(config).encode()).hexdigest()


def run(activate=False,retry=None,expected_binding=None):
    target = selected()
    file = target.root/"native-thread.json"
    workspace = ROOT if (ROOT/".codex/config.toml").is_file() else ROOT.parent
    saved = read(file,{})
    previous = saved.get("thread","")
    # 已产生历史的线程可能保留首次开发者指令。范围变更必须重新显式激活，
    # 禁止无提示沿用旧权限或在每次重启时重新创建线程。
    rules_hash = revision(target.c)
    changed = bool(previous and saved.get("rules")!=rules_hash)
    with only_worker(target):
        with exclusive(wait=8):
            workflow.require_peer_idle(target.c)
            if expected_binding is not None:
                # 登录会话中的任务可以被系统重新拉起。再次启动时禁止跟随新的工程或线程。
                from background import binding
                if (activate or retry or not valid_id(previous)
                        or expected_binding != binding(target.root.name,previous)):
                    raise Stopped("后台服务的项目、设备或线程已经变化，请重新核对")
            if not activate:
                if changed:
                    raise Stopped("专用指令已更新，请核对范围后执行 activate")
                if not valid_id(previous):
                    raise Stopped("请先在本人授权的工作区启用专用线程")
                current(target,previous)
                if retry:
                    reset_unclaimed(current(target,previous),retry)
                    print("已恢复未领取的原批次。",flush=True)
                    return
            elif Queue(target).mcp.get("bound") not in ("",None,previous,os.environ.get("CODEX_THREAD_ID")):
                raise Stopped("请由原绑定者启用，或先由本人在 Mac 解除已有绑定")
        with NativeRPC(workspace) as server:
            thread = verify(server,target,"" if changed else previous)
            if not previous or changed:
                # 空线程在某些 Codex 版本退出时不会持久化。首次通过只读工具回合确认真的可以执行。
                probe = server.begin("首次自检。仅调用一次原生 quare_status，禁止执行其他操作。",common.identifier())
                server.complete(probe,timeout=180)
                if not any(e==("mcp","quare_status","completed",probe) for e in server.events):
                    raise Stopped("当前模型未完成原生工具调用")
            if activate:
                with exclusive(wait=8):
                    attach(target,thread,previous if changed else os.environ.get("CODEX_THREAD_ID"))
                    save(file,dict(thread=thread,verified=time.time(),tools=list(TOOLS),rules=rules_hash))
                print("专用线程绑定完成，已核验原生 MCP。",flush=True)
                return
            if not server.status().get("thisSession"):
                raise Stopped("原生调用与本机绑定的线程不一致")
            try:
                listen(target,server)
            finally:
                health(target,thread,"专用服务已停止",False)


def listen(target,server):
    thread = server.thread
    wait = 3
    print(f"已连接 {target.c['scheme']} 专用 Codex 会话。保持此窗口运行，在手机上发送或退回标注即可。",flush=True)
    while True:
        if server.process.poll() is not None:
            raise Problem("Codex App Server 已退出，请重新启动专用服务")
        try:
            task = tick(target,thread,server.process)
        except Stopped:
            raise
        except (Problem,OSError):
            # 设备锁屏、掉线或工作台正在同步时只重试传输，绝不自动重发已投递的任务。
            health(target,thread,"暂时无法核对设备或安装，将自动重试同步",False)
            time.sleep(wait)
            wait=min(wait*2,60)
            continue
        wait=3
        if task:
            print("收到新批次，正在唤醒专用线程…",flush=True)
            health(target,thread,"正在唤醒专用 Codex 会话")
            deliver(server,target,*task)
            print("本批已完成，继续监听手机反馈。",flush=True)
        else:
            if server.process.poll() is not None:
                continue
            # 仅在此轮没有中断诊断时显示空闲。使用队列的原子快照避免持锁跨越休眠。
            issue = pending_problem(Queue(target))
            health(target,thread,issue or "原生 MCP 已连接，正在监听手机",not issue)
            time.sleep(wait)
