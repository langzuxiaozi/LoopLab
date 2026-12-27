"""手机与模型之间的诊断边界。仅允许预先约定的数据类型，不能在事件中附加文字。"""
import source_scope

GESTURES = {"tap", "control", "drag", "scrollGesture"}
LOGS = {"library_open", "detail_open", "editor_focus"}
VIEWS = {"UIWindow", "UILabel", "UIButton", "UIStackView", "UITableView", "UICollectionView",
         "UIScrollView", "UIControl", "UIImageView", "UIView"}


def _events(items, kinds, limit, window):
    return (isinstance(items, list) and len(items) <= limit
            and all(isinstance(x, dict) and x.keys() == {"kind", "secondsAgo"}
                    and isinstance(x["kind"], str) and x["kind"] in kinds
                    and type(x["secondsAgo"]) is int and 0 <= x["secondsAgo"] <= window for x in items))


def valid(value, config=None):
    # 再次在 Mac 端用本工程的精确事件集合检查，不能借用另一个产品的日志权限。
    from target_scope import policy
    registration = policy(config)
    logs = ({code for group in registration["events"].values() for code in group}
            if registration else LOGS)
    if not isinstance(value, dict) or value.keys() - {"trail", "logs", "hierarchy", "keyboard"}:
        return False
    if "keyboard" in value:
        box = value["keyboard"]
        if (not isinstance(box, list) or len(box) != 4
                or not all(type(n) is int and 0 <= n <= 32768 for n in box)
                or box[2] == 0 or box[3] == 0):
            return False
    tree = value.get("hierarchy")
    return (isinstance(tree, list) and len(tree) <= 8 and all(isinstance(n, str) and n in VIEWS for n in tree)
            and _events(value.get("trail"), GESTURES, 20, 60) and _events(value.get("logs"), logs, 12, 30))


def permitted(config, ticket):
    """同步和交付分别检查。旧项目、未发送草稿及已撤销的权限不得通过 show 向模型转发。"""
    data = ticket.get("observations")
    if ticket.get("sent") is True and valid(data, config) and source_scope.enabled(config, "diagnostics"):
        return {"observations": data}
    return {}
