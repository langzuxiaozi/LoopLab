"""LoopLab 对 QUARE 公开工具的独立实现。声明与校验共用一份参数表，避免两套规则漂移。"""


def string(size=256, description=""):
    schema = {"type": "string", "minLength": 1, "maxLength": size}
    if description:
        schema["description"] = description
    return schema


def choice(*options):
    return {"type": "string", "enum": list(options)}


def strings(count, size=256, minimum=0):
    return {"type": "array", "items": string(size), "minItems": minimum, "maxItems": count}


FLAG = {"type": "boolean"}
TEXT = string()
POSITIVE = {"type": "integer", "minimum": 1}
COMMON = {
    "bundle": string(512, "应用名称或 Bundle ID。省略时使用当前选择。"),
    "agent_session": string(200, "仅在宿主没有提供线程身份时填写当前会话 ID。"),
    "from_command": FLAG,
}
SEND = {"send_id": TEXT}
ITEM = {"id": TEXT}
TARGETS = {**ITEM, "ids": strings(256, minimum=1)}
WORK = {**ITEM, **SEND, "revision": POSITIVE, "files": strings(256, 4096)}
LOOK = {**ITEM, **SEND, "include_screenshot": FLAG}
REVIEW = {**TARGETS, "action": choice("accept", "return", "reopen"),
          "comment": string(2000), "number": POSITIVE}
DEVICE = {"device": TEXT, "platform": choice("sim", "device"), "team": TEXT}
# 登记和切换 Scheme 使用相同的构建选择。设备切换不接受这些字段，避免扩大已授权的范围。
BUILD = {"scheme": TEXT, "target": string(256, "Scheme 有多个可运行应用时，指定唯一的 App Target"),
         "source_root": string(4096, "传工程根目录或业务子目录的绝对路径。选根目录时按 App Target 和本地依赖识别源码。")}
TOOLS = {}


def tool(name, description, fields=None, required=(), readonly=False):
    full = "quare_" + name
    schema = {"type": "object", "properties": {**COMMON, **(fields or {})}, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    TOOLS[full] = {"name": full, "description": description, "inputSchema": schema,
                   "annotations": {"readOnlyHint": readonly, "openWorldHint": not readonly}}


# 工具名称及主要参数来自公开 Skill。扩展管理参数由本项目定义，以本文件的 schema 为准。
tool("inbox_next", "独占领取一批已发送标注，也可按明确要求绑定或释放会话。仅首次主动请求传 from_command。"
     "读取 projectPath、replyLanguage 与当前轮要求。构建回修传原 send_id 和 build_fixed，无需再次答复。",
     {**SEND, "start_from_pending": FLAG, "take_over": FLAG, "unassign": FLAG, "build_fixed": TEXT})
tool("inbox_progress", "对已领取的标注报告实时进度。开始用 fixing，切换步骤更新 step，编辑前列出工程相对路径。",
     {**WORK, "stage": choice("fixing"), "step": string(80)}, ("id", "send_id"))
tool("inbox_resolve", "逐条答复。提问不改码。复用同一 request_id 重试，最后一项关闭批次，安装由宿主调度。",
     {**WORK, "request_id": TEXT, "as": choice("fixed", "answered", "not-reproduced", "noted", "needs-info"),
      "note": string(300), "summary": string(300), "changes": strings(3, 300, 1), "check": string(300),
      "copy_folder": string(4096)}, ("id", "as", "note"))
tool("inbox_pending", "只读查看当前待办，不领取。", LOOK, readonly=True)
tool("inbox_show", "查看单条与历史图片。include_screenshot 可附带全屏图。", LOOK, ("id",), True)
tool("inbox_sync", "同步当前目标的标注、进度、图片、回复和本人决定。", LOOK)
tool("status", "查询当前应用、会话及安装状态。wait_seconds 可等待变化。", {
    **SEND, "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 60}}, readonly=True)
tool("devices", "列出已连接的测试目标，不自动选择。", readonly=True)
tool("device_select", "按用户指定切换设备。需 from_command。", DEVICE, ("device",))
tool("install", "按本人请求安装开发副本或跳过待安装项。跳过不等于安装成功。", {
    **SEND, "action": choice("start", "waive")}, ("action",))
tool("review_preview", "预览决定和图片，返回用于核验版本的 expected。退回或重开需提供理由。", REVIEW, readonly=True)
tool("review_decide", "本人确认后原样传回 expected。无法交互确认时回到手机或 Mac 验收。", {
    **REVIEW, "expected": {"type": "object"}}, ("expected",))
tool("history", "查看标注历史，show=schemes 查询 Scheme。", {
    **ITEM, "show": TEXT, "limit": POSITIVE, "archived": FLAG}, readonly=True)
tool("archive", "按用户要求归档或恢复标注，保留历史。", {
    **TARGETS, "action": choice("archive", "restore")}, ("action",))
tool("send_control", "按明确要求发送、停止、重试、释放或转交批次。", {
    **TARGETS, **SEND, "action": choice("send", "stop", "retry", "release", "transfer"),
    "agent": TEXT, "to_session": TEXT}, ("action",))
tool("app_add", "登记本人指定的 Xcode 项目或工作区。需 from_command。", {
    **DEVICE, **BUILD, "path": string(4096, "工程目录、.xcodeproj 或 .xcworkspace 的绝对路径"),
    "name": TEXT}, ("path",))
tool("app_manage", "重命名、移除登记、切换 Scheme 或选择应用。仅 action=scheme 可重新指定 target 和 source_root。", {
    "action": choice("rename", "remove", "scheme", "select"), "name": TEXT, **BUILD}, ("action",))
tool("settings", "查询设置。只按明确请求修改，需 from_command。", {
    "reply_language": TEXT, "reuse_conversation": FLAG, "background_sync": FLAG,
    "agent": TEXT, "model": TEXT, "automatic_updates": FLAG, "usage_statistics": FLAG})
tool("agent", "检查 Agent 连接或按要求连接、修复、断开。", {
    "action": choice("status", "connect", "repair", "disconnect"), "agent": TEXT})
tool("conversations", "查询、绑定或释放会话。显式开启 auto_wake 才允许主动唤醒。", {
    **SEND, "action": choice("list", "release", "bind"), "auto_wake": FLAG})
tool("doctor", "只读检查本地工具链及连接状态。", readonly=True)
tool("storage", "查看用量或按明确要求清理可再生成的构建缓存。", {"action": choice("status", "clean")})


def valid(value, rule):
    """只解释本模块声明的 JSON Schema 子集。严格区分 bool 和 int，拒绝越界和空文本。"""
    kind = rule["type"]
    if kind == "string":
        return (type(value) is str and value.strip() != "" and "\x00" not in value
                and ("enum" not in rule or value in rule["enum"])
                and ("maxLength" not in rule or len(value) <= rule["maxLength"]))
    if kind == "boolean":
        return type(value) is bool
    if kind == "integer":
        return type(value) is int and value >= rule["minimum"] and (
            "maximum" not in rule or value <= rule["maximum"])
    if kind == "array":
        return (type(value) is list and rule["minItems"] <= len(value) <= rule["maxItems"]
                and all(valid(v, rule["items"]) for v in value))
    return kind == "object" and type(value) is dict


def argument_problem(name, args):
    """返回可在同一 MCP 调用修正的错误。业务状态与权限判断仍集中在 dispatch。"""
    schema = TOOLS[name]["inputSchema"]
    properties = schema["properties"]
    for key in schema.get("required", ()):
        if key not in args:
            return "invalidArguments", f"缺少 {key} 参数"
    for key, value in args.items():
        if key not in properties:
            return "invalidArguments", "未知参数，请先核对 tools/list"
        if not valid(value, properties[key]):
            code = {"step": "invalidStep", "files": "invalidPaths", "note": "invalidReply",
                    "changes": "invalidEvidence", "summary": "invalidEvidence", "check": "invalidEvidence"}
            return code.get(key, "invalidArguments"), f"{key} 的类型、取值或长度不正确"
    return None
