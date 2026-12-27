"""只读核对真机单条或多页面原生会话记录。任何缺失均明确报告，绝不改动队列或模拟用户决定。"""
from common import read, Problem, valid_id


def require(ok, reason):
    if not ok:
        raise Problem(reason)


def audit(target, uid):
    return _audit_item(target, uid, read(target.root/"queue.json", {}))


def _audit_item(target, uid, queue, *, grouped=False):
    """保留旧版单条的多轮校验。批次内各项可以首轮就通过，必须用同一份冻结队列交叉验证。"""
    require(valid_id(uid),"请选择真实存在的标注 ID")
    root = target.root
    m = queue.get("mcp",{})
    item = queue.get("items",{}).get(uid)
    require(item and item["ticket"]["sent"],"未找到已发送的标注")
    report = item["report"]
    require(report["state"]=="accepted" and len(report["rounds"]) >= (1 if grouped else 2),
            "批次中仍有条目尚未验收" if grouped else "尚未完成本人多轮验收")
    require(read(root/"sent.json",{}).get(uid)==report,"手机回写报告尚未同步")
    owner = read(root/"native-thread.json",{}).get("thread")
    require(valid_id(owner),"缺少项目专用线程记录")
    result = []
    sends, installs, turns, owners = set(), set(), set(), set()
    request = item["ticket"]["note"]
    for n,reply in enumerate(report["rounds"],1):
        send,install = reply.get("sendID"),reply.get("installID")
        batch = m.get("batches",{}).get(send,{})
        # 允许修复前先澄清。把“没有装包的答复”和“实际装包”分开核对，保留切换线程的事实。
        clarification = reply["result"]=="needs-info" and not installs and n<len(report["rounds"])
        require(reply.get("number")==n and reply["request"]==request and (clarification or reply["result"]=="fixed"),
                "回复轮次与手机要求不一致，或最后一轮没有提交修复")
        require(valid_id(send) and send not in sends and batch.get("revisions",{}).get(uid)==n
                and batch.get("state")=="closed" and valid_id(batch.get("owner"))
                and (clarification or batch.get("owner")==owner)
                and batch.get("notice")=="nativeCompleted","没有找到专用线程完成本批的回执")
        attempt = batch.get("nativeAttempt")
        require(valid_id(attempt),"该批没有原生唤醒记录")
        event = read(root/"native-events"/(attempt+".json"),{})
        turn = event.get("turn")
        require(valid_id(turn) and turn not in turns and event.get("thread")==batch["owner"]
                and event.get("send")==send and event.get("attempt")==attempt
                and event.get("result")=="completed","原生回合未完成或归属不一致")
        calls = [e["tool"] for e in event["events"] if "tool" in e and e.get("status")=="completed"]
        require("quare_inbox_next" in calls and "quare_inbox_progress" in calls and "quare_inbox_resolve" in calls
                and calls.index("quare_inbox_next")<calls.index("quare_inbox_progress")<calls.index("quare_inbox_resolve"),
                "原生领取、进度或提交证据不全")
        steps = [row["step"] for row in batch["steps"] if row["id"]==uid]
        require(steps and batch.get("claimed",0)>=batch["requestedAt"],"缺少本条领取或进度记录")
        if clarification:
            require(not install and batch.get("install")=="notRequired" and not batch.get("modified"),
                    "澄清回合与实际变更记录不符")
        else:
            require(valid_id(install) and install not in installs and batch.get("installID")==install
                    and batch.get("install")=="installed","无有效的独立安装记录")
            rec = read(root/"receipts"/(install+".json"),{})
            require(rec.get("id")==install and rec.get("target")==target.udid and rec.get("bundle")==target.bundle,
                    "启动回执与目标不符")
            diff = root/"sends"/send/"changes.diff"
            after = target.local/f"{uid}.{n}.after.png"
            require(diff.is_file() and diff.stat().st_size and after.is_file() and after.stat().st_size,
                    "缺少真实源码差异或复拍原件")
            installs.add(install)
        d = read(target.local/f"{uid}.{n}.decision.json",{})
        require(d.get("id")==uid and type(d.get("number")) is int and d["number"]==n and
                d.get("action")==("accept" if n==len(report["rounds"]) else "return"),"缺少手机退回或本人接受记录")
        request = d.get("comment","").strip()
        sends.add(send)
        owners.add(batch["owner"])
        turns.add(turn)
        result.append(dict(round=n,send=send,install=install,request=reply["request"],reply=reply["reply"],
                           result=reply["result"],recoveredAttempts=len(batch.get("previousAttempts",[])),
                           progress=steps,tools=calls,files=batch["modified"],decision=d["action"],comment=request,
                           secondsToClaim=round(batch["claimed"]-batch["requestedAt"],2)))
        if not clarification and any(item["ticket"].get(k) for k in ("browse", "viewport", "elements")):
            # 每轮只对照该轮复拍和领取时冻结的位置。事后重新索引当前文件会丢掉历史行号。
            from workflow import confirm_frame
            snapshot = {"ticket":item["ticket"]}
            require(confirm_frame(target,snapshot,reply), "本轮复拍的页面或元素与原标注不一致")
            result[-1]["sourceLocations"] = batch.get("sourceLocations",{}).get(uid,[])
            if "matched" in snapshot:
                proof = snapshot["matched"]
                result[-1]["frame"] = dict(browse=proof.get("browse"),identifier=proof.get("identifier"),
                                          requestedAtLaunch=bool(rec.get("browse") and rec["browse"]==proof.get("browse")))
                if proof.get("manual"):
                    result[-1]["frame"]["manual"] = True
                if proof.get("restoredLayers"):
                    result[-1]["frame"]["restoredLayers"] = proof["restoredLayers"]
                if grouped:
                    result[-1]["frame"].update({key: proof.get(key) for key in
                                                ("viewport", "launchID", "launchBrowse", "launchViewport")})
    return dict(id=uid,source="Codex App Server",sameThread=len(owners)==1,installedVersions=len(installs),
                accepted=True,rounds=result)


def _check_pages(target, send, batch, members, used_processes):
    """同一安装可打开多个页面。逐页对照 Mac 的请求与手机的实际启动参数，不能仅靠构建号认定自动返回。"""
    build = batch["installID"]
    plan = read(target.root / "visits" / (build + ".json"), {})
    pages = plan.get("pages", [])
    require(plan.get("installID") == build and pages, "本批没有对应安装的复拍计划")
    receipt = read(target.root / "receipts" / (build + ".json"), {})
    remaining = set(members)
    automatic = 0
    for index, page in enumerate(pages):
        ids, browse = page.get("ids"), page.get("browse")
        require(isinstance(ids, list) and ids and all(valid_id(uid) for uid in ids)
                and len(set(ids)) == len(ids) and remaining.issuperset(ids), "页面清单重叠或混入其他批次")
        remaining.difference_update(ids)
        viewport_id = None if browse else ids[0]
        if index == 0:
            require(receipt.get("browse") == browse and receipt.get("viewportID") == viewport_id,
                    "首个页面与首次安装的启动凭证不一致")
        requested = bool(page.get("requestedAt") and not page.get("error"))
        verified = requested and bool(page.get("verifiedAt"))
        processes = set()
        for uid in ids:
            entry = members[uid]
            frame = entry.get("frame", {})
            require(entry["send"] == send and entry["install"] == build and frame
                    and frame.get("browse") == browse and (browse or frame.get("viewport")),
                    "复拍条目、版本或页面地址不匹配")
            frame["requestedAtLaunch"] = requested
            process = frame.get("launchID")
            if valid_id(process):
                processes.add(process)
            if (frame.get("manual") or not valid_id(process) or frame["launchBrowse"] != browse
                    or frame["launchViewport"] != viewport_id):
                verified = False
        # 同一页可共用同一帧，同一进程却不可能收到两套不同的启动参数。
        verified = verified and len(processes) == 1 and processes.isdisjoint(used_processes)
        used_processes.update(processes)
        automatic += int(verified)
        for uid in ids:
            members[uid]["frame"]["automatic"] = verified
    require(not remaining, "复拍计划遗漏了批次成员")
    return len(pages), automatic


def audit_batch(target, send):
    """先验首批发送清单，再按每条的轮次追踪退回。共享编译只计一次，单条回修必须是新的安装。"""
    from workflow import submission_ids
    require(valid_id(send), "请提供多页面首次领取的批次 ID")
    queue = read(target.root / "queue.json", {})
    batches = queue.get("mcp", {}).get("batches", {})
    first = batches.get(send, {})
    revisions = first.get("revisions", {})
    require(2 <= len(revisions) <= 8 and all(n == 1 for n in revisions.values()),
            "请指定含多条标注的首次提交批次")
    rows = queue.get("items", {})
    submission = rows.get(next(iter(revisions)), {}).get("submission")
    require(valid_id(submission) and all(rows.get(uid, {}).get("submission") == submission for uid in revisions)
            and set(submission_ids(target.local / (submission + ".send.json"))) == set(revisions),
            "手机原始发送清单与领取成员不一致")
    # 每项先独立核对原生调用、源码差异、启动回执、复拍与手机决定，再按 send 汇总共同的证据。
    items, groups = [], {}
    for uid in revisions:
        item = _audit_item(target, uid, queue, grouped=True)
        require(item["rounds"][0]["send"] == send and item["sameThread"], "标注初批或会话发生变化")
        for entry in item["rounds"]:
            require(entry["result"] == "fixed", "当前批次包含未提交修复的轮次")
            groups.setdefault(entry["send"], {})[uid] = entry
        items.append(item)
    installs, processes = set(), set()
    initial_pages = total_pages = automatic = 0
    for sid, members in groups.items():
        batch = batches[sid]
        require(batch["owner"] == first["owner"] and set(batch["revisions"]) == set(members)
                and (sid == send or (set(members) <= set(revisions)
                     and len(set(batch["revisions"].values())) == 1 and min(batch["revisions"].values()) > 1)), "退回批次混入了其他条目或会话")
        require(batch["installID"] not in installs, "回修复用了旧安装")
        installs.add(batch["installID"])
        # 原生工具事件只记录调用类别，逐项归属须由批次内的答复记录补足。
        calls = next(iter(members.values()))["tools"]
        require(calls.count("quare_inbox_resolve") >= len(members)
                and calls.count("quare_inbox_progress") >= len(members), "缺少批次逐项原生调用")
        for uid, entry in members.items():
            answer = batch.get("done", {}).get(uid, {})
            require(answer.get("id") == uid and answer.get("send_id") == sid and answer.get("as") == "fixed"
                    and answer.get("revision", entry["round"]) == entry["round"]
                    and answer.get("note", "").strip() == entry["reply"], "单条答复和批次不符")
        count, completed = _check_pages(target, sid, batch, members, processes)
        total_pages += count
        automatic += completed
        if sid == send:
            initial_pages = count
    require(initial_pages >= 2, "首批未覆盖多个页面")
    return dict(source="Codex App Server", send=send, submission=submission, initialInstall=first["installID"],
                initialPageCount=initial_pages, sameThread=True, accepted=True, installedVersions=len(installs),
                automaticPages=automatic, totalPages=total_pages, allPagesAutomatic=automatic == total_pages, items=items)
