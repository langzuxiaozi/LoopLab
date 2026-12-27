"""工具端按工程、设备配置可恢复路径。原始标注只能匹配清单，不能新增构造入口。"""
import json
import re
from common import Problem, read, storage


def valid_stack(value):
    """仅持久化真实控制器类型。允许 ObjC 类名或显式 Swift 模块名，不接收选择器和参数。"""
    return (isinstance(value, list) and 2 <= len(value) <= 8
            and all(isinstance(s, str) and len(s) <= 128 and
                    re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)?", s)
                    for s in value)
            and len(set(value)) == len(value))


def routes(c, root):
    """配置只适用于此次选择的构建缓存。未登记的宿主不引入页面工厂。"""
    path = root / "navigation.json"
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768 or root != storage(c):
        raise Problem("导航配置必须是当前项目构建目录内的小型普通文件")
    config = read(path)
    if (not isinstance(config, dict) or config.get("scope") != root.name
            or config.get("version") != 1 or set(config) - {"scope", "version", "paths", "tabHosts"}):
        raise Problem("导航清单版本或工程归属不匹配")
    paths = config.get("paths")
    if (not isinstance(paths, list) or not 1 <= len(paths) <= 32 or not all(map(valid_stack, paths))
            or len({tuple(p) for p in paths}) != len(paths)):
        raise Problem("导航路径需要不重复的根页面及 1 到 7 个无参浏览页")
    return paths


def tab_hosts(root):
    """非系统页签只能声明已核实暴露标准 viewControllers、selectedIndex 的容器类型。"""
    hosts = read(root / "navigation.json", {}).get("tabHosts", [])
    if (not isinstance(hosts, list) or len(hosts) > 8
            or not all(valid_stack(["UIViewController", name]) for name in hosts) or len(set(hosts)) != len(hosts)):
        raise Problem("自定义页签容器名称无效")
    return hosts


def swift(paths, hosts=()):
    # 所有值在上面被限制为标识符，不能夹带插值表达式或 Swift 代码。
    return ("    static let navigationPaths: [[String]] = " + json.dumps(paths) + "\n" +
            "    static let navigationTabs: [String] = " + json.dumps(hosts) + "\n")
