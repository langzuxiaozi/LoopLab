"""自动唤醒回归。只替换 App Server 和真机外部调用，队列、锁与手机文件协议走实际实现。"""
import os
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from .test_pipeline import Sandbox
else:
    from test_pipeline import Sandbox

import common
import inbox
import native_agent as service
import workflow


class NativeTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.boot()
        common.save(common.CONFIG,self.config)
        self.thread=common.identifier()
        with common.exclusive():
            service.attach(self.device,self.thread,None)
        env=patch.dict(os.environ,{"LOOPLAB_NATIVE_SCOPE":self.device.root.name})
        env.start()
        self.addCleanup(env.stop)

    def tick(self):
        return service.tick(self.device,self.thread)

    def call(self,op,who=None,**args):
        return inbox.dispatch("quare_"+op,args,who or self.thread)[0]

    def test_no_duplicate_after_actual_return_and_accept(self):
        uid=self.write_ticket("ask",note="免运费吗")
        first,attempt=self.tick()
        # 另一同步者抢先看见相同的 sent，或上次请求结果不确定，均不能再次投递。
        self.assertIsNone(self.tick())
        self.assertEqual(self.call("inbox_next",send_id=first)["state"],"next")
        self.assertIsNone(self.tick())
        answer={"id":uid,"send_id":first,"revision":1,"as":"answered","note":"已免运费"}
        self.assertEqual(self.call("inbox_resolve",**answer)["state"],"closed")
        self.assertTrue(self.call("inbox_resolve",**answer)["replay"])
        self.decision(uid,1,action="return",comment="门槛多少")
        second,again=self.tick()
        self.assertNotEqual(first,second)
        self.assertNotEqual(attempt,again)
        item=self.call("inbox_next",send_id=second)["items"][0]
        self.assertEqual(item["request"],"门槛多少")
        self.assertEqual(item["rounds"][0]["reply"],"已免运费")
        self.assertEqual(self.call("inbox_next",send_id=first)["state"],"notClaimed")
        self.call("inbox_resolve",**dict(answer,send_id=second,revision=2,note="满五十"))
        self.decision(uid,2)
        self.assertIsNone(self.tick())
        self.assertEqual(self.report(uid)["state"],"accepted")

    def test_draft_not_delivered_and_other_thread_never_owns_or_sees_attachment(self):
        uid=self.write_ticket("ask",sent=False)
        self.assertIsNone(self.tick())
        sent=self.write_ticket("ask")
        sid,_=self.tick()
        self.assertEqual(self.call("inbox_next",common.identifier(),send_id=sid)["state"],"scopeChanged")
        self.assertEqual(self.call("inbox_show",id=sent)["state"],"notClaimed")
        with patch.dict(os.environ,{"LOOPLAB_NATIVE_SCOPE":""}):
            self.assertEqual(self.call("inbox_next",send_id=sid)["state"],"boundToOtherSession")
        self.call("inbox_next",send_id=sid)
        self.assertEqual(self.call("inbox_show",id=uid)["state"],"notClaimed")
        self.assertEqual(self.call("inbox_show",id=sent)["state"],"shown")

    def test_scope_change_and_duplicate_worker_fail_closed(self):
        with service.only_worker(self.device):
            with self.assertRaises(service.Stopped),service.only_worker(self.device):
                self.fail("只允许一个工作进程")
        with self.assertRaises(service.Stopped):
            service.attach(self.device,common.identifier(),common.identifier())
        common.save(common.CONFIG,dict(self.config,device="SIM-2"))
        with self.assertRaises(service.Stopped):
            self.tick()
        self.assertEqual(self.call("status")["state"],"scopeChanged")

    def test_turn_runs_outside_lock_and_receipts_are_separate_from_acceptance(self):
        uid=self.write_ticket("ask",note="本条数据不可拼入唤醒指令")
        sid,attempt=self.tick()
        def begin(text,key):
            self.assertNotIn("本条数据",text)
            self.assertIn(sid,text)
            self.assertEqual(key,attempt)
            with common.exclusive():
                pass
            return "turn"
        def complete(turn,on_event,should_stop=None):
            on_event(("mcp","quare_inbox_show","completed","stale"))
            self.call("inbox_next",send_id=sid)
            on_event(("mcp","quare_inbox_next","completed",turn))
            self.call("inbox_resolve",**{"id":uid,"send_id":sid,"as":"answered","note":"已说明"})
            on_event(("mcp","quare_inbox_resolve","completed",turn))
            on_event(("end",turn,"completed",""))
        server=SimpleNamespace(thread=self.thread,begin=begin,complete=complete)
        service.deliver(server,self.device,sid,attempt)
        events=common.read(self.device.root/"native-events"/(attempt+".json"))
        self.assertEqual(len(events["events"]),2)
        self.assertEqual(self.report(uid)["state"],"answered")
        self.assertIsNone(self.tick())

    def test_registered_failed_claim_only_retries_once(self):
        # 旧尝试须确定没有任何编辑或成功调用。第二次失败也不能继续自动消耗模型额度。
        self.write_ticket()
        sid,original=self.tick()
        def complete(turn,on_event,should_stop=None):
            on_event(("mcp","quare_inbox_next","failed",turn))
            on_event(("end",turn,"completed",""))
        server=SimpleNamespace(thread=self.thread,begin=lambda *args:"turn",complete=complete)
        with patch("target_scope.policy",return_value={"version":1}):
            service.deliver(server,self.device,sid,original)
        retry,second=self.tick()
        self.assertEqual(sid,retry)
        self.assertNotEqual(original,second)
        self.assertEqual(service.active(workflow.Queue(self.device))["previousAttempts"],[original])
        with self.assertRaises(service.Stopped):
            service.deliver(server,self.device,retry,second)
        self.assertIsNone(self.tick())

    def test_registered_approval_denied_stays_stopped(self):
        self.write_ticket()
        sid,attempt=self.tick()
        def complete(turn,on_event,should_stop=None):
            on_event(("mcp","quare_inbox_next","failed",turn))
            on_event(("approval","denied"))
            on_event(("end",turn,"completed",""))
        server=SimpleNamespace(thread=self.thread,begin=lambda *args:"turn",complete=complete)
        with patch("target_scope.policy",return_value={"version":1}),self.assertRaises(service.Stopped):
            service.deliver(server,self.device,sid,attempt)
        self.assertIsNone(self.tick())

    def test_delivery_lost_response_does_not_repeat_model_turn(self):
        self.write_ticket()
        sid,attempt=self.tick()
        def fail(*args):
            raise common.Problem("连接中断")
        with self.assertRaises(common.Problem):
            service.deliver(SimpleNamespace(thread=self.thread,begin=fail),self.device,sid,attempt)
        self.assertIsNone(self.tick())

    def test_preexisting_queued_send_resumes_once(self):
        self.write_ticket("ask")
        # 旧工作台也可能先完成同步，只应让专用线程调度一次。
        with common.exclusive():
            q=workflow.Queue(self.device)
            q.sync()
            sid=q.mcp["active"]
        self.assertEqual(self.tick()[0],sid)
        self.assertIsNone(self.tick())

    def test_heartbeat_expires_without_exposing_old_worker(self):
        with service.only_worker(self.device):
            service.health(self.device,self.thread,"测试")
            self.assertTrue(workflow.snapshot(self.config)["mcp"]["nativeReady"])
            service.health(self.device,common.identifier(),"其他线程")
            self.assertFalse(workflow.snapshot(self.config)["mcp"]["nativeReady"])
            service.health(self.device,self.thread,"已退出",False)
            self.assertFalse(workflow.snapshot(self.config)["mcp"]["nativeReady"])
            # 模拟终端被强制关闭，保留刚刚写入的、看起来仍有效的心跳。
            service.health(self.device,self.thread,"测试")
        self.assertFalse(workflow.snapshot(self.config)["mcp"]["nativeReady"])

    def test_audit_requires_both_phone_decisions_and_distinct_installations(self):
        # 构造完全隔离的正例，再逐项损坏关键证据。真实队列始终只读，测试不能代替本人验收。
        import native_audit
        root=self.device.root
        uid=self.write_ticket(note="修改文字")
        self.tick()
        q=workflow.Queue(self.device)
        report=q.rows[uid]["report"]
        report["state"]="accepted"
        q.mcp["batches"].clear()
        common.save(root/"native-thread.json",dict(thread=self.thread))
        for n in (1,2):
            sid,aid,install,turn=(common.identifier() for _ in range(4))
            report["rounds"].append(dict(number=n,request="修改文字" if n==1 else "改颜色",
                                         reply="已修改",result="fixed",sendID=sid,installID=install))
            q.mcp["batches"][sid]=dict(owner=self.thread,notice="nativeCompleted",state="closed",
                    revisions={uid:n},nativeAttempt=aid,claimed=3,requestedAt=1,modified=["App.swift"],
                    steps=[dict(id=uid,step="已修改")],install="installed",installID=install)
            events=[dict(tool="quare_inbox_"+op,status="completed") for op in ("next","progress","resolve")]
            common.save(root/"native-events"/(aid+".json"),dict(thread=self.thread,send=sid,attempt=aid,
                        result="completed",turn=turn,events=events))
            common.save(root/"receipts"/(install+".json"),self.receipt(install))
            common.save_bytes(root/"sends"/sid/"changes.diff",b"example")
            common.save_bytes(self.device.local/f"{uid}.{n}.after.png",b"example")
            decision=self.device.local/f"{uid}.{n}.decision.json"
            common.save(decision,dict(id=uid,number=n,action="return" if n==1 else "accept",
                                      comment="改颜色" if n==1 else ""))
        q.flush()
        self.assertEqual(len(native_audit.audit(self.device,uid)["rounds"]),2)
        common.save(decision,dict(id=uid,number=1,action="accept"))
        with self.assertRaisesRegex(common.Problem,"缺少手机"):
            native_audit.audit(self.device,uid)
        common.save(decision,dict(id=uid,number=2,action="accept"))
        report["rounds"][1]["installID"]=report["rounds"][0]["installID"]
        q.flush()
        with self.assertRaisesRegex(common.Problem,"安装记录"):
            native_audit.audit(self.device,uid)

    def test_only_conclusive_preclaim_failure_can_be_rearmed(self):
        self.write_ticket()
        sid,attempt=self.tick()
        q=workflow.Queue(self.device)
        with self.assertRaises(service.Stopped):
            service.reset_unclaimed(q,sid)
        record=dict(thread=self.thread,send=sid,result="completed",
                    events=[dict(tool="quare_inbox_next",status="completed")])
        file=self.device.root/"native-events"/(attempt+".json")
        common.save(file,record)
        with self.assertRaises(service.Stopped):
            service.reset_unclaimed(q,sid)
        record["events"][0]["status"]="failed"
        common.save(file,record)
        service.reset_unclaimed(q,sid)
        next_id,next_attempt=self.tick()
        self.assertEqual(sid,next_id)
        self.assertNotEqual(attempt,next_attempt)
        self.call("inbox_next",send_id=sid)
        with self.assertRaises(service.Stopped):
            service.reset_unclaimed(workflow.Queue(self.device),sid)

    def test_only_selected_sources_and_no_editor_alias(self):
        import sends
        source=self.project/"Sources"
        source.mkdir()
        (source/"Page.swift").write_text("let value = 1")
        overlay=self.project/"Overlay"
        overlay.mkdir()
        (overlay/"Editor.swift").write_text("let unrelated = 3")
        q=workflow.Queue(self.device)
        q.target.c=dict(q.target.c,sourceRoot=str(source))
        files=sends.source_files(q)
        self.assertEqual({str(f) for f in files},{"Page.swift"})
        batch=dict(baseline={str(f):"" for f in files})
        self.assertEqual(sends.paths(q,batch,{"files":["Page.swift"]}),["Page.swift"])
        for path in ("../App.swift","Overlay/Editor.swift","../Overlay/Editor.swift"):
            with self.subTest(path=path), self.assertRaises(sends.Refused):
                sends.paths(q,batch,{"files":[path]})

    def test_device_selection_requires_the_matching_verified_install(self):
        # 两种配置分别模拟 confirm_boot 留下的三份证据，切换设备或项目后原证据无效。
        legacy=dict(self.config,scheme="Journey",platform="device",team="PERSONAL")
        # 自动识别只允许已核对的整工程清单或独立业务目录。这里不伪造工程根目录的授权。
        (self.project/"Client").mkdir()
        scoped=dict(legacy,container=str(self.project/"Journey.xcworkspace"),target="Client",
                    sourceRoot=str(self.project/"Client"))
        with self.assertRaises(common.Problem):
            common.edit_root(dict(scoped,sourceRoot=str(self.project)))
        for config in (legacy,scoped):
            common.save(common.CONFIG,config)
            target=service.Target(config)
            with self.assertRaises(service.Stopped):
                service.selected()
            record=self.receipt(self.build)
            common.save(target.root/"installed.json",record)
            with self.assertRaises(service.Stopped):
                service.selected()
            common.save(target.root/"receipts"/(self.build+".json"),record)
            common.save_bytes(target.local/"ready.txt",self.build.encode())
            self.assertEqual(service.selected().c,config)
            common.save(target.root/"attempt.json",dict(record,id=common.identifier()))
            with self.assertRaises(service.Stopped):
                service.selected()
            for change in (dict(target="other"),dict(bundle="other")):
                wrong=dict(record,**change)
                common.save(target.root/"attempt.json",wrong)
                common.save(target.root/"installed.json",wrong)
                common.save(target.root/"receipts"/(self.build+".json"),wrong)
                with self.assertRaises(service.Stopped):
                    service.selected()
            common.save(common.CONFIG,dict(config,device="different"))
            with self.assertRaises(service.Stopped):
                service.selected()

    def test_native_status_must_match_selected_installation(self):
        status=dict(bundle=self.device.bundle,platform="device",installation=self.build)
        server=SimpleNamespace(connect=lambda *_:self.thread,status=lambda:status,
            inventory=lambda:dict(runtimeStatus="connected",tools=service.TOOLS))
        self.assertEqual(service.verify(server,self.device,""),self.thread)
        status["installation"]=common.identifier()
        with self.assertRaises(service.Stopped):
            service.verify(server,self.device,"")

    def test_app_server_exit_during_sync_leaves_batch_unattempted(self):
        self.write_ticket("ask", sent=True)
        dead = SimpleNamespace(poll=lambda: 1)
        self.assertIsNone(service.tick(self.device, self.thread, dead))
        self.assertTrue(workflow.snapshot(self.config)["mcp"]["nativeCanResume"])
        self.assertIsNotNone(self.tick())
        self.assertIsNone(self.tick())

    def test_native_stop_waits_for_end_then_delete_one_and_keep_listening(self):
        import recycle
        a, b = self.write_ticket("ask"), self.write_ticket("ask")
        sid, attempt = self.tick()
        def complete(turn, on_event, should_stop):
            self.assertEqual(self.call("inbox_next", send_id=sid)["state"], "next")
            entry = dict(id=a, source=self.build, state="working", version=0, round=0, runID=sid)
            req = dict(id=common.identifier(), action="stop", restore=False, entries=[entry])
            common.save(self.out / (req["id"] + ".trash.json"), req)
            # 模拟四秒后的手机轮询。即使原生服务正在等回复，仍能接收停止意图。
            with patch.object(service, "time", SimpleNamespace(monotonic=lambda: 1e30, time=common.time.time)):
                self.assertTrue(should_stop())
            self.assertEqual(self.report(a)["state"], "stopping")
            self.assertEqual(self.report(b)["state"], "stopping")
            with self.assertRaises(common.Problem):
                recycle.change(workflow.Queue(self.device), dict(restore=False, entries=[
                    dict(entry, state="stopping", version=1)]), 1)
            self.assertEqual(self.call("inbox_next", send_id=sid)["state"], "stopped")
            self.assertEqual(self.call("inbox_resolve", **{"id":a,"send_id":sid,"as":"answered","note":"迟到"})["state"], "stopped")
            on_event(("end", turn, "interrupted", ""))
        server = SimpleNamespace(thread=self.thread, begin=lambda *_: "turn", complete=complete)
        service.deliver(server, self.device, sid, attempt)
        self.assertIsNone(self.tick())
        self.assertEqual(self.report(a)["state"], "stopped")
        entry = dict(id=a, source=self.build, state="stopped", version=self.report(a)["trashVersion"], round=0)
        recycle.submit_mac(workflow.Queue(self.device), dict(restore=False, entries=[entry]))
        self.assertEqual(self.report(b)["state"], "stopped")
        self.assertIn(a, workflow.Queue(self.device).data["trash"])
        self.write_ticket("ask")
        self.assertNotEqual(self.tick()[0], sid)

    def test_withdraw_last_reserved_task_does_not_reserve_again(self):
        import recycle
        uid = self.write_ticket("ask")
        sid, attempt = self.tick()
        entry = dict(id=uid, source=self.build, state="sent", version=0, round=0)
        def complete(turn, on_event, should_stop):
            recycle.submit_mac(workflow.Queue(self.device), dict(action="withdraw", restore=False, entries=[entry]))
            self.assertTrue(should_stop())
            self.assertEqual(self.call("inbox_next", send_id=sid)["state"], "notClaimed")
            on_event(("end", turn, "interrupted", ""))
        server = SimpleNamespace(thread=self.thread, begin=lambda *_: "turn", complete=complete)
        service.deliver(server, self.device, sid, attempt)
        self.assertIsNone(self.tick())
        self.assertEqual(self.report(uid)["state"], "withdrawn")
