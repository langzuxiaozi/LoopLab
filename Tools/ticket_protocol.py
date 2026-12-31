"""标注协议的兼容入口。状态和身份是稳定字段，界面文案只用于显示和读取旧票据。"""
from common import Problem, valid_id

# 终态可保留在历史里。未复拍的修改永远不计为 accepted。
TERMINAL = frozenset(("accepted", "withdrawn", "stopped", "unverified"))
# 进程退出时只处理仍依赖该进程的任务。waiting 跨进程等待设备证据，不能按中断处理。
EXECUTING = frozenset(("working", "stopping", "building"))
BUSY = EXECUTING | {"waiting"}
REVIEWABLE = frozenset(("review", "answered"))
STATES = TERMINAL | BUSY | REVIEWABLE | {"draft", "sent", "failed"}
IDENTITY_FIELDS = {"framework", "identityKind", "ambiguous"}
ELEMENT_FIELDS = {"identifier", "label", "role", "rect", "site"} | IDENTITY_FIELDS
_LEGACY_REPEATED = ("UIKit · 重复实例", "UIKit · 重复业务标识", "SwiftUI · 重复实例")


def ambiguous(element):
    return element.get("ambiguous", element.get("role") in _LEGACY_REPEATED)


def creation(element):
    if "identityKind" in element:
        return element["identityKind"] == "creation"
    role = element.get("role", "")
    return role == "UIKit · 重复实例" or role.startswith("UIKit · 创建 · ")


def valid_identity(element):
    """三个新字段须成组出现。新旧读者对含糊实例和创建锚点不能作相反的判断。"""
    if not IDENTITY_FIELDS.intersection(element):
        return True
    kind = element.get("identityKind")
    framework = element.get("framework")
    if (framework not in ("uikit", "swiftui") or type(element.get("ambiguous")) is not bool
            or kind not in ("creation", "business", "inferred", "none")):
        return False
    if kind == "creation" and framework != "uikit" or kind == "inferred" and framework != "swiftui":
        return False
    if (kind == "none") != (not element.get("identifier")):
        return False
    role = element["role"]
    if role in _LEGACY_REPEATED and not ambiguous(element):
        return False
    return not creation({"role": role}) or kind == "creation"


def needs_reselection(ticket):
    elements = ticket.get("elements")
    return bool(elements and ambiguous(elements[0]))


def abandon(item, number, installation):
    """放弃只结束当前安装的等待，不改动源码或抹去旧轮次。防止离线决定命中新包。"""
    report = item["report"]
    last = report["rounds"][-1] if report["rounds"] else {}
    if (report["state"] != "waiting" or type(number) is not int or number < 1
            or last.get("number") != number or last.get("result") != "fixed"
            or not valid_id(installation) or installation != last.get("installID")):
        raise Problem("等待状态、轮次或安装已变化，请刷新后再决定")
    last["verification"] = "abandoned"
    report.update(state="unverified", message="已放弃本轮复拍，保留源码和历史。如需继续请重新圈选。")
