"""源码清单只保存文件身份，不在常驻进程里保留整个工程的文本。"""
from collections.abc import Mapping
import os
from pathlib import Path
import stat

from common import ROOT, Problem, dependency_manifest, excluded_directory, read


def enabled(config, feature):
    """权限只由 Mac 本地配置决定。容器、业务子目录、产品和 Scheme 必须同时匹配。"""
    if not config:
        return False
    from target_scope import policy
    registration = policy(config)
    if registration:
        # 登记一旦存在，就按这份配置决定每一项能力。某项缺失时若再查示例配置，
        # 刻意关闭的功能可能仅因为工程路径与示例相同而重新打开。
        return registration.get(feature) is True
    for row in read(ROOT / "Tools/DevelopmentProfiles.json", []):
        if (row.get(feature) is True
                and all(config.get(key) == row[key] for key in ("target", "scheme", "bundle"))
                and all(config.get(key) == str(ROOT / row[key]) for key in ("container", "sourceRoot"))):
            return True
    return False


def _identity(info):
    # 纳秒时间和文件身份一起检查，可以识别原子替换、硬链接、同长度编辑。
    return info.st_dev, info.st_ino, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def walk_sources(root, *, synchronized=False):
    """仅供旧版独立目录和 PBX 同步组使用。嵌套的清单必须由各自的依赖解析器处理。"""
    def fail(_error):
        raise Problem("无法完整枚举业务目录，请检查读取权限")

    for base, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        if (not synchronized or Path(base) != root) and any(map(dependency_manifest, files)):
            dirs.clear()
            continue
        dirs[:] = sorted(d for d in dirs if not excluded_directory(d) and not (Path(base) / d).is_symlink())
        yield from (Path(base) / name for name in sorted(files))


def eligible(path, root):
    """即使 Target 明列了某条路径，也不接受第三方目录、生成文件、包清单或根目录外的文件。"""
    if not path.is_relative_to(root) or path == root:
        return False
    name = path.name
    return (path.suffix in (".swift", ".m", ".h") and not name.startswith((".", "Package@swift-"))
            and not dependency_manifest(name)
            and not name.endswith(("-Swift.h", ".generated.swift", ".generated.m", ".generated.h"))
            and not any(map(excluded_directory, path.relative_to(root).parts[:-1]))
            and path.resolve() == path)


class Sources(Mapping):
    """枚举 O(文件数)，文本按访问逐个读取。取用时发现并发变动则停止，不混用两版内容。"""
    def __init__(self, folder, mixed=False, *, members=None):
        self.root = Path(folder)
        self.mixed = mixed
        self.index = {}
        total = 0
        # 有目标清单时只访问成员，避免为无关 App 或庞大的 Pods 目录支付遍历和读文件成本。
        paths = walk_sources(self.root) if members is None else (self.root / p for p in sorted(members))
        for path in paths:
            if (not mixed and path.suffix != ".swift") or not eligible(path, self.root):
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                raise Problem("业务源码已移除，请重新保存工程")
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                continue
            total += info.st_size
            if info.st_size > 16 << 20 or total > 128 << 20 or len(self.index) >= 20000:
                raise Problem("业务目录超过单文件 16 MiB、总计 128 MiB 或 20000 个源文件，请缩小范围")
            self.index[path.relative_to(self.root)] = _identity(info)
        if not self.index:
            raise Problem("未在所选目录找到允许使用的业务源码")

    def __iter__(self):
        return iter(self.index)

    def __len__(self):
        return len(self.index)

    def __contains__(self, key):
        # Mapping 默认通过 __getitem__ 试读。定位时会对每个索引条目问一次“文件还在吗”，
        # 这里仅查清单，避免同一文件反复读盘。文件版本等到真正读取时再核对。
        return key in self.index

    def __getitem__(self, key):
        expected = self.index[key]
        path = self.root / key
        try:
            if path.resolve() == path:
                # 从枚举到真正读盘之间，编辑器可能用同名新文件替换了原件。
                # fstat 检查已打开的文件描述符，能确认读到的是哪个文件。读取前后各核对一次，
                # 还可以发现读取过程中发生的原地修改。发现变化就让调用者重新建立清单。
                with open(path, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
                    if _identity(os.fstat(stream.fileno())) == expected:
                        # 限长读取避免检查完大小后文件继续增长。保留原始换行符供摘要与差异核对。
                        data = stream.read(expected[3] + 1)
                        if len(data) == expected[3] and _identity(os.fstat(stream.fileno())) == expected:
                            return data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise Problem("业务源码必须为 UTF-8，无法读取 " + str(key)) from error
        except OSError:
            pass
        raise Problem("运行期间源文件已变化，请核对后重试")

    def __eq__(self, other):
        # 两份清单可以来自隔离副本，不能直接比较 inode。逐文件比较避免 Mapping 默认复制全部文本。
        if not isinstance(other, Mapping) or self.keys() != other.keys():
            return False
        return all(self[p] == other[p] for p in self)
