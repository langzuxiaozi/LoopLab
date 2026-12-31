"""多文件写回的检查点。调用方持工作台写锁，业务工程仍允许开发者同时编辑。"""
import difflib
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from common import Problem, read, save, save_bytes


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprints(files):
    return {str(path): digest(text.encode()) for path, text in files.items()}


def _local(path):
    if path.resolve() != path:
        raise Problem("写回记录不能通过符号链接读写")
    return path


def load(archive):
    path = _local(archive / "plan.json")
    if not path.exists():
        return None
    plan = read(path)
    if (not isinstance(plan, dict) or plan.get("version") != 1 or not isinstance(plan.get("root"), str)
            or not all(isinstance(plan.get(k), dict) for k in ("before", "after", "modes"))
            or not plan["after"] or plan["after"].keys() != plan["modes"].keys()
            or not plan["after"].keys() <= plan["before"].keys()):
        raise Problem("写回计划不完整，请核对本批备份")
    return plan


def prepare(project, before, after, archive, baseline, desired, answers=None):
    """原文、新文和差异全部就绪后才发布计划。此前发生失败没有修改业务源码。"""
    patch, modes, changed = [], {}, {}
    for path in sorted(before):
        key = str(path)
        if baseline[key] == desired[key]:
            continue
        old, new = before[path], after[path]
        if not new.strip():
            raise Problem("拒绝空文件覆盖")
        if digest(old.encode()) != baseline[key] or digest(new.encode()) != desired[key]:
            raise Problem("准备写回时源码或编辑副本已变化")
        modes[key] = (project / path).stat().st_mode & 0o777
        changed[key] = desired[key]
        save_bytes(_local(archive / "before" / path), old.encode())
        save_bytes(_local(archive / "after" / path), new.encode())
        patch.extend(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                          "a/" + key, "b/" + key))
    save_bytes(_local(archive / "changes.diff"), "".join(patch).encode())
    plan = dict(version=1, root=str(project), before=baseline, after=changed, modes=modes, answers=answers)
    save(_local(archive / "progress.json"), 0)
    save(_local(archive / "plan.json"), plan)
    return plan


def _read(path):
    info = path.lstat()
    if (path.resolve() != path or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or info.st_size > 16 << 20):
        raise Problem("写回目标或备份不再是独立的业务文件")
    return path.read_bytes()


def _replace(path, raw, expected, mode):
    # 先在目标目录写好临时文件及权限，再做最后一次摘要检查。这样大文件写入期间用户
    # 保存的更新也会被发现，替换成功但进程立刻退出时则无需补一次 chmod。
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as temp:
            temp.write(raw)
            temp.flush()
            os.fchmod(temp.fileno(), mode)
        if digest(_read(path)) != expected or path.stat().st_mode & 0o777 != mode:
            raise Problem("写入前业务源码已变化，请核对当前差异和备份")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def resume(project, current, archive, plan):
    """只顺着同一份计划继续，无法辨认的版本必须由开发者核对，绝不自动覆盖或回滚。"""
    before, changes = plan["before"], plan["after"]
    # 候选路径只取自本次重新登记校验后的清单，历史计划不能额外指定写入位置。
    if plan["root"] != str(project) or set(map(str, current)) != set(before):
        raise Problem("当前业务源码范围与写回计划不符")
    paths = sorted(p for p in current if str(p) in changes)
    cursor = _local(archive / "progress.json")
    done = read(cursor)
    if type(done) is not int or not 0 <= done <= len(paths):
        raise Problem("写回进度缺失或损坏，请核对本批备份")
    actual = fingerprints(current)
    expected = before.copy()
    # 每写完一项就记一次进度。进程可能在 rename 成功和进度落盘之间退出，所以只有
    # 游标指向的一项可以已经是新版本。更早的文件若退回原文，应视为用户主动撤销。
    for i, path in enumerate(paths):
        key = str(path)
        mode = plan["modes"][key]
        if type(mode) is not int or not 0 <= mode <= 0o777 or (project / path).stat().st_mode & 0o777 != mode:
            raise Problem("业务文件权限已变化，请先核对")
        if i < done or (i == done and actual[key] == changes[key]):
            expected[key] = changes[key]
        if (digest(_read(archive / "after" / path)) != changes[key]
                or digest(_read(archive / "before" / path)) != before[key]):
            raise Problem("本批源码备份或待写内容已变化，已停止写回")
    if actual != expected:
        raise Problem("原工程已被其他操作修改，请保留当前内容并核对本批差异")
    for i in range(done, len(paths)):
        path = paths[i]
        key = str(path)
        if actual[key] != changes[key]:
            raw = _read(archive / "after" / path)
            if digest(raw) != changes[key]:
                raise Problem("本批待写内容已变化，已停止写回")
            _replace(project / path, raw, before[key], plan["modes"][key])
        save(cursor, i + 1)
    # 另一个编辑器不受工作台锁约束。若它在写 B 期间改动了 A，也不要误报整批成功。
    for path in paths:
        if digest(_read(project / path)) != changes[str(path)]:
            raise Problem("写回期间先前保存的文件已变化，请先核对差异")
