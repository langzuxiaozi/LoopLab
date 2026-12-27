"""只读复核四页真机实测。取最晚一次四条首次提交，拒绝拼接不同批次或用汇总状态替代原件。"""
from pathlib import Path
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"Tools"))
import common
import native_audit
import observations
import target
import transfer
import workflow


def check():
    require=native_audit.require
    c=common.selection()
    require(c.get("target")=="Market" and c.get("platform")=="device","当前工作台没有选择晴屿市集真机")
    t=target.Target(c)
    data=common.read(t.root/"queue.json")
    batches=data.get("mcp",{}).get("batches",{})
    first=max((b for b in batches.values() if len(b["revisions"])==4 and set(b["revisions"].values())=={1}),
              key=lambda b:b["created"],default=None)
    require(first is not None,"尚未收到同一条四页发送清单")
    audit=native_audit.audit_batch(t,first["id"])
    require(audit["initialPageCount"]==4,"四条提交并未覆盖四个不同页面")
    rows=data["items"]
    details=[]
    installs=set()
    for item in audit["items"]:
        uid=item["id"]
        row=rows[uid]
        ticket=row["ticket"]
        source=common.read(t.local/(uid+".json"))
        obs=observations.permitted(c,ticket).get("observations")
        require(obs is not None and obs==source.get("observations"),"诊断未通过本机与手机原始记录交叉验证")
        installs.add(ticket["installID"])
        rounds=[]
        for n,reply in enumerate(row["report"]["rounds"],1):
            batch=batches[reply["sendID"]]
            # 同一文件可承载多个页面。每项重新验证实际提交的源码路径与编译差异是否相交。
            files=batch["done"][uid].get("files",[])
            require(files and set(files)<=set(batch["modified"]),"答复中包含未修改的文件")
            require(workflow.confirm_frame(t,dict(ticket=ticket),reply),"有页面未核对复拍证明")
            installs.add(reply["installID"])
            rounds.append(dict(files=files,decision=item["rounds"][n-1]["decision"],
                               locations=batch.get("sourceLocations",{}).get(uid,[])[:1]))
        details.append(dict(page=ticket["browse"],trail=len(obs["trail"]),events=[x["kind"] for x in obs["logs"]],
                            keyboard=obs.get("keyboard"),depth=len(obs["hierarchy"]),rounds=rounds))
    # 旧版业务包不会保留在 DerivedData。仅核对它们当时已经归档的双端验证回执。
    for build in installs:
        proof=common.read(t.root/"receipts"/(build+".json"),{})
        require(proof.get("id")==build and proof.get("target")==t.udid and proof.get("bundle")==t.bundle
                and set(proof.get("identity",{}))=={"main","debug","resources"},"缺少三项构建身份记录")
    latest=common.read(t.root/"installed.json")
    ledger=common.read(t.root/"transfer.json")
    product=t.root/"DD/Build/Products/Debug-iphoneos/Market.app"
    require(ledger["build"]==latest["id"] and ledger["identity"]==latest["identity"]==transfer.identity(product),
            "当前签名副本已变化")
    return dict(builds=audit["installedVersions"],automatic=audit["automaticPages"],total=audit["totalPages"],
                sameThread=audit["sameThread"],details=details)


if __name__=="__main__":
    try:
        print(json.dumps(check(),ensure_ascii=False,indent=2))
    except common.Problem as error:
        raise SystemExit(str(error))
