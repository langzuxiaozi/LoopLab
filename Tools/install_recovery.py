"""将安装尝试关联到队列中的具体轮次。所有调用都在同一个工作台写锁内执行。"""
import json
import agent
import common
import writeback
from operation_log import measure
import ticket_protocol as protocol


def source_stamp(config, *, workspace=False):
    """相同的批次和轮次可能先后构建两版代码。只在落盘时保存清单摘要，不复制源码。"""
    if workspace:
        from target_scope import editor_root
        files = agent.sources(editor_root(config), mixed=True)
    else:
        files = agent.project_sources(config)
    return writeback.digest(json.dumps(writeback.fingerprints(files), sort_keys=True).encode())


def remember(queue, build, stamp, rows):
    # 编译可能失败，所以直到 Target 准备启动时才登记。保存后即使进程退出，
    # 仍能把迟到的设备回执与原批次对应起来，不借用同一工程上一次成功安装。
    queue.data["pendingInstall"] = dict(
        id=build, batch=queue.mcp.get("active"), sources=stamp,
        rounds={i["ticket"]["id"]: i["report"]["rounds"][-1]["number"] for i in rows})
    common.save(queue.file, queue.data)


def attach(queue, build, rows, *, persist=True):
    """及时回执和迟到回执共享相同的状态转换。只有拿到启动证据才能填 installID。"""
    for item in rows:
        report = item["report"]
        last = report["rounds"][-1]
        last["installID"] = build
        if protocol.needs_reselection(item["ticket"]):
            last["verification"] = "ambiguous"
            report.update(state="unverified", message="多个实例共享标识，修改尚未验证。请重新圈选唯一目标。")
        else:
            report.update(state="waiting", message="已安装，回到原页面后将自动截图")
        item.pop("resume", None)
    queue.data.pop("pendingInstall", None)
    if persist:
        common.save(queue.file, queue.data)


def reconcile(queue, active):
    """只认当前尝试、当前启动、历史回执及完整任务集合一致的情况。不能救活已放弃的任务。"""
    pending = queue.data.get("pendingInstall")
    if not pending or not active or not common.valid_id(active.get("id")):
        return False
    target = queue.target
    uid = active["id"]
    batch_id = pending.get("batch")
    if (pending.get("id") != uid or active.get("target") != target.udid or active.get("bundle") != target.bundle
            or queue.mcp.get("active") != batch_id
            or common.read(target.root / "attempt.json") != active
            or common.read(target.root / "installed.json") != active
            or common.read(target.root / "receipts" / (uid + ".json")) != active):
        return False
    rounds = pending.get("rounds")
    if not isinstance(rounds, dict) or not rounds:
        return False
    batch = queue.mcp.get("batches", {}).get(batch_id)
    if batch_id:
        if not batch or batch["state"] not in ("installing", "buildFailed"):
            return False
        fixed = {key: batch["revisions"][key] for key, answer in batch["done"].items() if answer["as"] == "fixed"}
        if fixed != rounds:
            return False
    rows = []
    for key, number in rounds.items():
        item = queue.rows.get(key)
        if not item or item.get("archived") or item.get("mcpSend") != batch_id:
            return False
        report = item["report"]
        last = report["rounds"][-1] if report["rounds"] else {}
        if (type(number) is not int or last.get("number") != number or last.get("sendID") != batch_id
                or last.get("result") != "fixed" or last.get("installID") != ""
                or report["state"] not in ("failed", "building")
                or (not batch_id and report["state"] == "failed" and item.get("resume") != "install")):
            return False
        rows.append(item)
    # V1 等回执期间可能已经在修复 V2。原工程与隔离编辑目录任一变化，
    # 都不能用迟到的 V1 抹掉 V2 的构建失败或让未经编译的修改进入验收。
    try:
        if pending.get("sources") != source_stamp(target.c):
            return False
        if batch and batch.get("isolated") and pending["sources"] != source_stamp(target.c, workspace=True):
            return False
    except (OSError, common.Problem, ValueError):
        return False
    # 迟到时用户可能早已自行操作设备，不重放原先的自动换页。只恢复等待和本批回执。
    # MCP 补登记时由 finish 一次保存轮次和批次。若分两次落盘，中途退出会留下
    # waiting 的条目和 buildFailed 的批次，重启后甚至可能再次触发构建。
    with measure(target.root, "recover", build=uid, batch=batch_id):
        attach(queue, uid, rows, persist=not batch_id)
        if batch_id:
            from sends import finish
            batch.update(installID=uid, recovered=True)
            finish(queue, batch, "installed")
    return True


def before_retry(queue):
    """显式重试前，先询问设备是否已运行本次安装的包。容器不存在时保留原重试路径。"""
    if not queue.data.get("pendingInstall"):
        return False
    try:
        queue.target.pull()
        receipt = queue.target.confirm_boot()
    except (common.Problem, OSError, ValueError):
        return False
    if not reconcile(queue, receipt):
        return False
    from sends import commit
    commit(queue)
    return True
