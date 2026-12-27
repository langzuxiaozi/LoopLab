"""Mac 工程目录。读取离线队列不触发同步、恢复、领取等有副作用的操作。"""
import json
import math
import os
from types import SimpleNamespace

import background
import common
from common import Problem
import management
import target
import workflow

FIELDS = "project scheme device platform team bundle container target sourceRoot".split()
WRITES = ("project-add", "project-select", "project-rename", "project-remove", "background")


def scope(c):
    """使用与 Mac 确认页一致的九项属性，空配置也必须显式传递。"""
    return [c.get(k, "") for k in FIELDS]


def _time(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise Problem("工程任务时间无效")
    return value


def _entry(uid, row):
    ticket, report = row["ticket"], row["report"]
    if not common.valid_id(uid) or uid != ticket["id"]:
        raise Problem("工程任务标识与来源记录不符")
    rounds = report.get("rounds", [])
    state = report["state"]
    note = row.get("pending") or ticket["note"]
    page = ticket.get("browse") or ticket.get("screen")
    sid = row.get("mcpSend") or report.get("sendID") or None
    if (not isinstance(rounds, list) or not isinstance(state, str) or not isinstance(note, str)
            or (sid and not common.valid_id(sid))):
        raise Problem("任务摘要格式不正确")
    # 发送后到答复落盘前，轮次还不在 rounds 中。草稿不显示虚构的第一轮。
    number = len(rounds) + int(state in ("sent", "working", "stopping"))
    return dict(id=uid, note=note, state=state, created=_time(ticket["created"]),
                page=page if isinstance(page, str) else None, sendID=sid, round=number or None)


def _queue(c):
    # 登记 ID 由完整配置派生。即使它看似有效，也不能沿链接越过本地数据根读取其他项目。
    path = common.storage(c) / "queue.json"
    if path.resolve() != path:
        raise Problem("拒绝通过链接读取工程记录")
    data = common.read(path, {})
    if (not isinstance(data, dict) or not isinstance(data.get("mcp", {}), dict)
            or not isinstance(data.get("items", {}), dict)):
        raise Problem("无法解析工程队列")
    return data


def catalog(added=None):
    """只从磁盘读摘要。屏幕图、签名团队、绑定和文件差异不跨工作台传递。"""
    selected = common.selection()
    entries = management.apps()
    # 单个离线队列损坏时隔离该来源。仍要让本人看到当前工程、停止后台；
    # 不允许拿残缺的目录继续切换或移除。当前队列自身损坏则直接停止操作。
    valid = []
    for item in entries:
        try:
            data = _queue(item["config"])
            item["synced"] = _time(data.get("synced", 0))
            item["items"] = [_entry(uid, row) for uid, row in data.get("items", {}).items()
                             if not row.get("archived")]
            valid.append(item)
        except (Problem, OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            if item["selected"]:
                raise Problem("当前工程的任务记录损坏，请先核对本地文件") from error
    info = background.state(selected)
    # 并发切换时丢弃过期视图，下一次刷新从新作用域整体读取。
    if selected != common.selection():
        raise Problem("工程已切换，请刷新目录")
    warning = "部分历史队列无法读取，已暂停目录变更。仍可停止当前后台监听。" if len(valid) != len(entries) else None
    return dict(apps=management._public(valid), background=info, addedID=added, warning=warning)


def _idle(c, *, leaving=True, removing=False):
    data = _queue(c)
    m = data.get("mcp", {})
    if (workflow.worker_running(common.storage(c)) or management.in_flight(data, leaving=leaving)
            or (removing and m.get("bound"))):
        raise Problem("请先完成在途任务和同步，停止监听后切换。移除前还需解除该工程的绑定")


def _select(current, new, apps):
    if current == new:
        return
    if background.state(current)["enabled"]:
        raise Problem("请先停止当前登录会话的后台服务")
    # 同一个工作台一次只允许一个执行端。锁还覆盖下方完整的配置核验和写入。
    for app in apps:
        _idle(app["config"], leaving=app["selected"])
    args = SimpleNamespace(project=new.get("container", new["project"]), scheme=new["scheme"],
                           target=new.get("target", ""), source_root=new.get("sourceRoot", ""),
                           device=new["device"], platform=new["platform"], team=new["team"])
    checked = target.configure(args)
    # 旧版六字段记录按原键恢复。不能因补充了 Xcode 推断结果就切换到一个空队列。
    if any(checked.get(k) != v for k, v in new.items()):
        raise Problem("原容器、产品或源码范围已经变化，请核对后重新登记")
    management.remember(current)
    common.save(common.CONFIG, new)
    common.status("已选择 " + new["scheme"])


def update(args):
    """仅从本地 CLI 调用，所有写入均在 owner.lock 下重新核对发起窗口。"""
    c = common.selection()
    raw = os.environ.get("LOOPLAB_SCOPE")
    if not raw or json.loads(raw) != scope(c):
        raise Problem("工程、设备或目标已改变，请刷新后重试")
    if args.op == "background":
        background.change(c, args.action, os.environ.get("LOOPLAB_SESSION", ""))
        return
    if args.op == "project-add":
        args.scheme = args.scheme or target.project_file({"project": args.project}).stem
        config = target.configure(args)
        management.remember(config)
        return common.storage(config).name
    apps = management.apps()
    entry = next((item for item in apps if item["id"] == args.id), None)
    if not entry:
        raise Problem("找不到指定的登记项，请刷新后重试")
    chosen = entry["config"]
    if args.op == "project-select":
        _select(c, chosen, apps)
    elif args.op == "project-rename":
        management.remember(chosen, args.name)
    elif args.op == "project-remove":
        if entry["selected"]:
            raise Problem("请先选择其他工程，不能移除当前登记")
        _idle(chosen, removing=True)
        registry = management._registry()
        del registry["apps"][args.id]
        common.save(common.HOME / "registry.json", registry)
    else:
        raise Problem("未知的工程管理操作")
