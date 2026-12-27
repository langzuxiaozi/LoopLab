"""只在项目专用 stdio 连接的请求边界加载本机明确发布的版本。"""
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import stat
import sys

import common

HERE = Path(__file__).resolve().parent


def _private(path):
    info = path.lstat()
    if (path.resolve()!=path or not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid()
            or info.st_mode & 0o022 or info.st_nlink!=1):
        raise ValueError("发布文件必须由当前用户持有，不能是链接或允许其他用户写入")
    return info.st_ino, info.st_mtime_ns, info.st_size


def _snapshot():
    # 发布记录只有摘要，不允许它传入路径、模块名或可执行命令。只收录本工具目录。
    hashes, codes = {}, {}
    for path in sorted(HERE.glob("*.py")):
        _private(path)
        data = path.read_bytes()
        hashes[path.name] = hashlib.sha256(data).hexdigest()
        if path.stem != "mcp_release":
            codes[path.stem] = compile(data, str(path), "exec", dont_inherit=True)
    return hashes, codes


def publish():
    """在回归测试后显式运行。项目配置或手机文件本身不能触发发布。"""
    import target_scope
    config = common.selection()
    if not target_scope.policy(config):
        raise common.Problem("请先登记所选工程的目标范围")
    root = common.storage(config)
    if root.resolve()!=root:
        raise common.Problem("拒绝通过链接发布")
    hashes,_ = _snapshot()
    common.save(root/"mcp-release.json",dict(scope=root.name, modules=hashes))


class Snapshot:
    """导入时使用已校验的同一份内存字节码，避免验证后文件被替换或读取过期 pyc。"""
    def __init__(self,codes):
        self.codes=codes

    def find_spec(self,fullname,path=None,target=None):
        if fullname in self.codes:
            return importlib.util.spec_from_loader(fullname,self)

    def create_module(self,spec):
        return None

    def exec_module(self,module):
        code=self.codes[module.__name__]
        module.__file__=code.co_filename
        exec(code,module.__dict__)


class Updates:
    def __init__(self):
        scope=os.environ.get("LOOPLAB_NATIVE_SCOPE","")
        self.path=(common.HOME/scope/"mcp-release.json" if re.fullmatch("[0-9a-f]{24}",scope) else None)
        self.seen=None
        self.loader=None

    def refresh(self,current):
        """只在上一条响应已经写完、下一条尚未执行时进入。失败回滚，永不重复分发请求。"""
        if not self.path:
            return current
        try:
            key=_private(self.path)
            if self.seen==key:
                return current
            self.seen=key
            if common.storage(common.selection())!=self.path.parent:
                return current
            hashes,codes=_snapshot()
            if common.read(self.path)!=dict(scope=self.path.parent.name,modules=hashes):
                return current
            loader=Snapshot(codes)
            names=set(codes) | (set(self.loader.codes) if self.loader else set())
            earlier={k:sys.modules[k] for k in names if k in sys.modules}
            if any(Path(getattr(m,"__file__","")).parent.resolve()!=HERE for m in earlier.values()):
                return current
            # 装载失败时恢复完整的旧模块集合。连接的协议版本、身份和可调用工具不能通过热更改变。
            before=list(sys.meta_path)
            if self.loader:
                sys.meta_path.remove(self.loader)
            sys.meta_path.insert(0,loader)
            for name in earlier:
                del sys.modules[name]
            try:
                import mcp_stdio, inbox
                fresh=mcp_stdio.Connection()
                if (not fresh.native or not current.native or fresh.tools!=current.tools
                        or fresh.expected_thread!=current.expected_thread or fresh.thread!=current.thread
                        or current.version and current.version not in mcp_stdio.VERSIONS):
                    raise ValueError("升级改变了授权或协议")
                fresh.version,fresh.ready,fresh.temporary=current.version,current.ready,current.temporary
            except Exception:
                sys.meta_path[:]=before
                for name in names:
                    sys.modules.pop(name,None)
                sys.modules.update(earlier)
                raise
            self.loader=loader
            return fresh
        except Exception:
            # 更新是可选操作。不能污染 stdio 或在加载错误时中止正在使用的连接。
            return current


if __name__=="__main__":
    publish()
