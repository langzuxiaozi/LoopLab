"""只供本机排障的阶段摘要。独立于任务状态，写入失败不能触发重试、覆盖安装或改变验收。"""
from contextlib import contextmanager
import time

from common import Problem, read, save, valid_id

LIMIT = 64
PHASES = {"writeback", "build", "mapping", "xcodebuild", "launch", "receipt", "recover", "transfer"}
RESULTS = {"ok", "io", "invalid", "interrupted", "failed"}


def recent(root):
    # 即使本地文件被意外替换，命令行也只输出固定枚举、整数和生成的 UUID。
    path = root / "operations.json"
    try:
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 65536:
            return []
        rows = read(path)
        if not isinstance(rows, list):
            return []
        return [r for r in rows[-LIMIT:] if isinstance(r, dict)
                and set(r) == {"phase", "result", "at", "elapsedMS", "build", "batch"}
                and r["phase"] in PHASES and r["result"] in RESULTS
                and all(v is None or valid_id(v) for v in (r["build"], r["batch"]))
                and all(type(v) is int and 0 <= v < 2**63 for v in (r["at"], r["elapsedMS"]))]
    except (OSError, RuntimeError, ValueError, TypeError):
        return []


@contextmanager
def measure(root, phase, *, build=None, batch=None, failures_only=False):
    """单调时钟计算耗时，系统时钟便于按时间核对。禁止保存异常文本或调用参数。"""
    start = time.monotonic()
    result = "ok"
    try:
        yield
    except BaseException as error:
        if isinstance(error, (KeyboardInterrupt, SystemExit)):
            result = "interrupted"
        elif isinstance(error, OSError):
            result = "io"
        elif isinstance(error, (ValueError, KeyError)):
            result = "invalid"
        else:
            result = "failed"
        raise
    finally:
        if phase in PHASES and (result != "ok" or not failures_only):
            try:
                row = dict(phase=phase, result=result, at=int(time.time()),
                           elapsedMS=round((time.monotonic()-start)*1000),
                           build=build if valid_id(build) else None, batch=batch if valid_id(batch) else None)
                path = root / "operations.json"
                if path.resolve() == path:
                    save(path, recent(root)[1-LIMIT:] + [row])
            except (OSError, RuntimeError, ValueError, Problem):
                pass
