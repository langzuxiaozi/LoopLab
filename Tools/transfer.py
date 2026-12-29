"""只对已登记产品启用。先校验当前安装，再导入变更，不把不确定的传输当作新决定。"""
import hashlib
import json
from pathlib import Path
import plistlib
import re
import time

from common import Problem, read, save, save_bytes, valid_id


def digest(file):
    h = hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def identity(app):
    """读取签名后实际产物。Xcode 分离业务动态库时，启动壳本身无法唯一标识业务代码。"""
    name = plistlib.loads((app/"Info.plist").read_bytes())["CFBundleExecutable"]
    if not name or name != Path(name).name:
        raise Problem("无效的产品可执行文件名")
    files = {"main":app/name, "debug":app/(name+".debug.dylib"), "resources":app/"_CodeSignature/CodeResources"}
    if not files["main"].is_file() or not files["resources"].is_file():
        raise Problem("缺少签名资源封印或主程序")
    return {key:digest(file) for key,file in files.items() if file.is_file()}


def _validate(manifest, attempt):
    if (not isinstance(manifest,dict) or not valid_id(attempt.get("id"))
            or manifest.get("build")!=attempt["id"] or not attempt.get("identity")
            or manifest.get("identity")!=attempt["identity"]):
        raise Problem("当前回执的构建编号、代码或资源与本次签名包不符")
    files = manifest.get("files")
    if not isinstance(files,dict) or "ready.txt" not in files or len(files)>20000:
        raise Problem("不完整的手机同步清单")
    for name,row in files.items():
        if name!="ready.txt":
            uid,_,suffix=name.partition(".")
            if not valid_id(uid) or not re.fullmatch(
                    r"json|(?:send|trash)\.json|(?:base\.|crop\.)?png|[1-9]\d{0,8}\.(?:after\.png|(?:decision|match)\.json)",suffix):
                raise Problem("手机同步清单含未知文件")
        if (not isinstance(row,dict) or set(row)!={"sha256","size"} or type(row["size"]) is not int
                or not 0<row["size"]<=(24<<20 if name.endswith(".png") else 512<<10)
                or not isinstance(row["sha256"],str) or not re.fullmatch("[0-9a-f]{64}",row["sha256"])):
            raise Problem("附件大小或摘要无效")
    return files


def _stamp(path):
    info=path.lstat()
    return [info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns]


def pull(target, attempt, container, work):
    """一次拉一份原子清单。网络中断时不公布任何半批，已验文件重试无需再传。"""
    def fetch(name, cap):
        dest=work/Path(name).name
        target._copy("from",container+"/"+name,dest)
        if dest.is_symlink() or not dest.is_file() or dest.stat().st_size>cap:
            raise Problem("设备返回的文件类型或大小不符")
        return dest
    try:
        manifest=read(fetch("sync.json",5<<20))
    except (ValueError,RecursionError) as error:
        raise Problem("手机传输清单损坏，等待下次同步") from error
    files=_validate(manifest,attempt)
    ledger=target.root/"transfer.json"
    old=read(ledger,{})
    cached=old.get("files",{})
    current={}
    changed=[]
    for name,meta in files.items():
        dst=target.local/name
        if dst.is_symlink() or dst.parent.resolve()!=dst.parent:
            raise Problem("本地附件目录不能使用链接")
        # 同长度的文件也可能换了内容。清单摘要和本地文件状态都与上次一致时才免读。
        # 若只是本地时间戳变了，重算摘要仍可省去一次设备传输。
        if dst.is_file() and dst.stat().st_size==meta["size"]:
            marker=[meta["sha256"],_stamp(dst)]
            if cached.get(name)==marker or digest(dst)==meta["sha256"]:
                current[name]=marker
                continue
        file=fetch("out/"+name,meta["size"])
        # sync.json 自身可以原子替换，但清单和附件是分次复制的。手机若在两次复制间
        # 更新了同名附件，就让下次同步重新取清单，避免混用两个时刻的数据。
        if file.stat().st_size!=meta["size"] or digest(file)!=meta["sha256"]:
            raise Problem("附件传输不完整，保留上一份同步结果")
        try:
            if name=="ready.txt" and file.read_text()!=attempt["id"]:
                raise Problem("设备启动回执与传输清单不符")
            if name.endswith(".json"):
                json.loads(file.read_bytes())
            if name.endswith(".png"):
                with file.open("rb") as stream:
                    if meta["size"]<8 or stream.seek(-8,2)<0 or stream.read()!=b'IEND\xaeB\x60\x82':
                        raise Problem("未完成的截图")
        except (ValueError,RecursionError) as error:
            raise Problem("手机附件编码错误") from error
        changed.append(name)
    # 文件写入有序，清单和启动回执最后生效。队列只在 pull 正常返回后才会读取。
    for name in sorted(changed,key=lambda n:n=="ready.txt" or n.endswith(".send.json")):
        dst=target.local/name
        save_bytes(dst,(work/name).read_bytes())
        current[name]=[files[name]["sha256"],_stamp(dst)]
    if old.get("build")!=attempt["id"] or current!=cached:
        save(ledger,dict(build=attempt["id"],identity=attempt["identity"],files=current,
                         downloaded=len(changed),reused=len(files)-len(changed),verifiedAt=time.time(),
                         bytes=sum(files[n]["size"] for n in changed)))
