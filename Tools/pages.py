"""同一安装的复拍顺序。只在现有队列的独占锁内运行，不另启后台任务。"""
import hashlib
import re
import time
from navigation import valid_stack

from common import Problem, read, save, valid_id
from instrument import resume_argument


def valid_viewport(value):
    """只允许 UIKit 选择标识和有限的整数几何。手机不能传文件名、命令或要执行的动作。"""
    if (not isinstance(value, dict) or not value or
            value.keys() - {"tab", "scroll", "offset", "extent", "anchor", "anchorY", "stack"}):
        return False
    if "stack" in value and not valid_stack(value["stack"]):
        return False
    for field in ("tab", "scroll"):
        # 与手机的 safe 保持一致，旧文件及外部输入同样不能携带长数字串与遮罩字段。
        if field in value and (not isinstance(value[field], str)
                               or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,95}", value[field])
                               or re.search(r"[0-9]{7}", value[field]) or value[field].endswith(".redact")):
            return False
    if "scroll" not in value:
        return not value.keys() - {"tab", "stack"}
    # 锚点与相对位置必须成对出现。不接受原始业务标识，也不能让布尔值冒充坐标。
    if "anchor" in value or "anchorY" in value:
        anchor, y = value.get("anchor"), value.get("anchorY")
        if (not isinstance(anchor, str) or not re.fullmatch(r"[0-9a-f]{24}", anchor) or
                type(y) is not int or abs(y) > 10_000_000):
            return False
    start, end = value.get("offset"), value.get("extent")
    return type(start) is int and type(end) is int and 0 <= start <= end <= 10_000_000 and end > 0


def _location(value, anchored):
    # 分页与验收共用同一位置定义。行前方高度变化后仍按该行距视口顶部的距离归组。
    point = ("anchor", value.get("anchor"), value.get("anchorY")) if anchored else (
        "geometry", value.get("offset"), value.get("extent"))
    return value.get("tab"), value.get("scroll"), point, tuple(value.get("stack", []))


def same_viewport(expected, actual):
    """与 LLViewport.matches 一致。旧票据只知绝对坐标，已指定的锚点不能事后降级。"""
    if expected is None:
        return actual is None
    if not valid_viewport(expected) or not valid_viewport(actual):
        return False
    anchored = "anchor" in expected
    if "stack" not in expected:
        # 旧标注没有记录栈，新增的观察结果不能让历史位置失效。
        actual = {k: v for k, v in actual.items() if k != "stack"}
    return _location(expected, anchored) == _location(actual, anchored)


def confirmed_reflow(ticket, proof):
    """只在本轮证明中验证文字重排。分页归组和主动滚动仍沿用原有的严格位置判断。"""
    old, now = ticket.get("viewport"), proof.get("viewport")
    layout = proof.get("reflow")
    if (not valid_viewport(old) or not valid_viewport(now) or not old.get("scroll")
            or ("stack" in old and old["stack"] != now.get("stack"))
            or old.get("scroll") != now.get("scroll") or old.get("tab") != now.get("tab")
            or "anchor" in old or "anchor" in now or old["offset"] != 0 or now["offset"] != 0
            or old["extent"] == now["extent"] or not isinstance(layout, dict)
            or layout.keys() != {"role", "labelHash", "rect"}):
        return False
    elements = ticket.get("elements")
    if not isinstance(elements, list) or not elements or not all(isinstance(e, dict) for e in elements):
        return False
    first = elements[0]
    label = first.get("label")
    # 使用原票据里的文字计算摘要，手机证明不重复携带用户原文。禁止弱化具名控件或源码定位。
    if (first.get("identifier") != "" or first.get("site") is not None or first.get("role") != "UILabel"
            or layout["role"] != first["role"] or not isinstance(label, str) or not label.strip()
            or len(label) >= 120 or any(0xD800 <= ord(c) <= 0xDFFF for c in label)
            or layout["labelHash"] != hashlib.sha256(label.encode()).hexdigest()
            or sum(e.get("identifier") == old["scroll"] for e in elements) != 1
            or sum(e.get("role") == "UILabel" and e.get("label") == label for e in elements) != 1):
        return False
    size = re.search(r" • ([1-9]\d{0,4})×([1-9]\d{0,4})\Z", str(ticket.get("screen")))
    a, b = first.get("rect"), layout["rect"]

    def valid_rect(r):
        return (isinstance(r, list) and len(r) == 4 and
                all(type(v) in (int, float) and 0 <= v <= 1 for v in r)
                and r[2] > 0 and r[3] > 0 and r[0] + r[2] <= 1.000001 and r[1] + r[3] <= 1.000001)

    if not size or not valid_rect(a) or not valid_rect(b):
        return False
    width, height = map(int, size.groups())
    # 例如标签换行多占了 20 点，滚动范围也应多出约 20 点。先把归一化矩形换回点，
    # 再核对左上角、宽度及两个高度差，避免把其他区域的增高也解释成这段文字换行。
    # UIKit 的尺寸以点为单位，滚动范围为整数。最多容忍一个点的取整误差。
    return (all(abs(a[i] - b[i]) * scale <= 1 for i, scale in enumerate((width, height, width))) and
            abs((b[3] - a[3]) * height - (now["extent"] - old["extent"])) <= 1)


def plan(config, fixing):
    """按标注创建时间排序，合并相同浏览地址。未知位置仍允许用户自行返回拍摄。

    仅处理本次有完整票据的修复，避免把问答、旧包或其他 App 混入导航计划。
    不向进程传入未经登记的路由。通用位置只以首条本机票据的 UUID 作为引用。
    """
    # 字典保留首次插入顺序。按时间遇到列表、详情、列表时，只需依次打开两页，
    # 但两条列表标注都要留在 ids 中，advance 会逐条核对是否已在这一页完成复拍。
    groups = {}
    for item in sorted(fixing, key=lambda x: x["ticket"].get("created", 0)):
        ticket = item["ticket"]
        uid, address = ticket.get("id"), ticket.get("browse")
        position = ticket.get("viewport")
        if not valid_id(uid):
            continue
        if address and resume_argument(config, address):
            key = ("address", address)
        elif not address and valid_viewport(position):
            key = ("viewport", ticket["screen"], _location(position, "anchor" in position))
        else:
            continue
        page = groups.setdefault(key, dict(browse=address, ids=[], requestedAt=None))
        page["ids"].append(uid)
    return list(groups.values())


def start(queue, build, pages):
    """将跨页计划绑到已启动的版本，使用独立文件，保留原始启动凭证不变。"""
    if not pages:
        return
    pages[0]["requestedAt"] = time.time()
    for index, page in enumerate(pages, 1):
        for uid in page["ids"]:
            queue.rows[uid]["report"]["message"] = f"第 {index}/{len(pages)} 页 · 正在按页复拍，请保持解锁"
    save(queue.target.root / "visits" / (build + ".json"), dict(installID=build, pages=pages))


def advance(queue, build):
    """先核实当前页所有复拍，再记录下一次启动意图。进程中止后至多自动请求一次。
    不靠 ready.txt 推断换页成功。用户已介入、等待超时或地址不可用时交还手动导航。
    """
    path = queue.target.root / "visits" / (build + ".json")
    state = read(path, {})
    if state.get("installID") != build or state.get("stopped") or state.get("finished"):
        return
    pages = state["pages"]

    def stop(reason):
        state["stopped"] = reason
        save(path, state)
        for page in pages:
            for uid in page["ids"]:
                report = queue.rows.get(uid, {}).get("report", {})
                if report.get("state") == "waiting":
                    report["message"] = reason + "，请手动回到标注页，在标注详情查看原因或手动复拍"

    now = time.time()
    for page in pages:
        rows = [queue.rows.get(uid) for uid in page["ids"]]
        if any(not row or not row["report"]["rounds"] or
               row["report"]["rounds"][-1].get("installID") != build for row in rows):
            return stop("页面所属版本已变更")
        outstanding = [r for r in rows if r["report"]["state"] == "waiting"]
        when = page["requestedAt"]
        if when is not None and not 0 <= now - when <= 45 and (outstanding or not page.get("verifiedAt")):
            return stop("自动恢复已超时")
        if outstanding:
            if when is not None:
                return
            # 先落盘再调用系统。若中途失败或命令超时，绝不重复终止 App。
            page["requestedAt"] = now
            save(path, state)
            try:
                queue.target.reopen(build, page["browse"], None if page["browse"] else page["ids"][0])
            except (OSError, Problem, ValueError):
                page["error"] = "打开失败"
                stop("未能自动打开下一页")
            return
        # Mac 上的接受或退回本身不能当作本次页面的证明。必须是这条标注本轮的匹配结果。
        for row in rows:
            proof = row.get("matched") or {}
            if (proof.get("installID") != build or proof.get("number") != row["report"]["rounds"][-1]["number"]
                    or proof.get("id") != row["ticket"]["id"]):
                return stop("复拍证据不完整")
            if proof.get("manual"):
                return stop("已手动复拍，后续页面需手动返回")
            stack = (row["ticket"].get("viewport") or {}).get("stack")
            if stack and page["ids"][0] == row["ticket"]["id"] and proof.get("restoredLayers") != len(stack) - 1:
                return stop("原页面已匹配，但未验证完整的自动跳转")
            # 用户自己走到正确页面也能拍到对比图。只有首次确认这页时能对上启动目标，
            # 才能继续自动重启换页，否则下一次 reopen 可能打断用户正在进行的操作。
            if len(pages) > 1 and not page.get("verifiedAt") and (
                    not valid_id(proof.get("launchID")) or proof.get("launchBrowse") != page["browse"]
                    or proof.get("launchViewport") != (None if page["browse"] else page["ids"][0])):
                return stop("用户已自行导航或未确认启动地址")
        if not page.get("verifiedAt"):
            page["verifiedAt"] = now
    state["finished"] = now
    save(path, state)
