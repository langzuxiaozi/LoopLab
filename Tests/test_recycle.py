"""隔离队列、真实文件传输和可控时间，不改动本机的历史与源码。"""
from unittest.mock import patch
if __package__:
    from .test_pipeline import Sandbox
else:
    from test_pipeline import Sandbox
import common
import recycle
import workflow


class RecycleCases(Sandbox):
    def setUp(self):
        super().setUp()
        self.boot()
        self.ids = [self.write_ticket(sent=False) for _ in range(2)]
        self.q = workflow.Queue(self.device)
        self.q.sync()

    def request(self, restore=False, ids=None):
        rows = self.q.data["trash"] if restore else self.q.rows
        entries = []
        for uid in ids or self.ids:
            r = rows[uid]["report"]
            entries.append(dict(id=uid, source=self.build, version=r.get("trashVersion", 0),
                                state=r["state"], round=len(r["rounds"])))
        return dict(id=common.identifier(), restore=restore, entries=entries)

    def submit(self, request):
        common.save(self.out / (request["id"]+".trash.json"), request)
        self.q.sync()

    def test_phone_batch_mac_restore_and_old_intent(self):
        req = self.request()
        self.submit(req)
        self.assertEqual(len(workflow.snapshot(self.config)["trash"]), 2)
        self.assertEqual(self.q.rows, {})
        uid = self.ids[0]
        recycle.change(self.q, self.request(True, [uid]), recycle.time.time())
        self.q.flush()
        self.q.sync()
        self.assertEqual(list(self.q.rows), [uid])
        report = common.read(self.phone / "in" / (uid+".json"))
        self.assertNotIn("deletedAt", report)
        self.assertEqual(report["trashVersion"], 2)

    def test_active_states_reject_full_batch(self):
        for state in ("stopping", "working", "building", "waiting", "unknown"):
            self.q.rows[self.ids[1]]["report"]["state"] = state
            with self.assertRaises(common.Problem):
                recycle.change(self.q, self.request(), 100)
            self.assertEqual(len(self.q.rows), 2)

    def test_expire_only_at_deadline_without_reimport(self):
        a,b = self.ids
        original = self.source.read_bytes()
        recycle.change(self.q, self.request(ids=[a]), 100)
        self.q.flush()
        for now in (99, 100, 101):
            with patch.object(recycle.time, "time", return_value=recycle.RETENTION + now):
                self.q.sync()
            self.assertEqual(a in self.q.data["trash"], now < 100)
            self.assertEqual((self.device.local / (a+".png")).exists(), now < 100)
            self.assertNotIn(a,self.q.rows)
            self.assertIn(b,self.q.rows)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(common.read(self.phone/"in"/(a+".json"))["state"], "purged")

    def test_changed_source_or_round_cannot_delete(self):
        for key, value in (("source",common.identifier()),("version",3),("round",1)):
            req = self.request()
            req["entries"][0][key]=value
            self.submit(req)
            self.assertEqual(len(self.q.rows),2)

    def test_mac_delete_phone_restore_keeps_rounds(self):
        uid = self.ids[0]
        r = self.q.rows[uid]["report"]
        r.update(state="accepted", rounds=[dict(number=1, reply="原答复",installID=self.build)])
        recycle.change(self.q, self.request(ids=[uid]), recycle.time.time())
        self.q.flush()
        self.submit(self.request(True,[uid]))
        self.assertEqual(self.q.rows[uid]["report"]["rounds"][0]["reply"], "原答复")

    def test_concurrent_change_invalidates_whole_request_and_releases_pending_rows(self):
        request = self.request()
        a,b = self.ids
        recycle.change(self.q, self.request(ids=[a]), recycle.time.time())
        self.submit(request)
        self.assertIn(b,self.q.rows)
        self.assertEqual(self.q.rows[b]["report"]["trashVersion"],1)
        self.q.sync()
        self.assertEqual(self.q.rows[b]["report"]["trashVersion"],1)

    def test_shared_batch_is_retained_until_last_member_expires(self):
        sid = common.identifier()
        folder = self.device.root / "sends" / sid
        folder.mkdir(parents=True)
        (folder/"changes.diff").write_text("共享差异")
        self.q.mcp["batches"] = {sid: dict(state="closed",revisions=dict.fromkeys(self.ids,1))}
        for i,uid in enumerate(self.ids):
            recycle.change(self.q,self.request(ids=[uid]),100+i)
        for i in range(2):
            with patch.object(recycle.time,"time",return_value=recycle.RETENTION+100+i):
                self.q.sync()
            self.assertEqual(folder.exists(), i==0)

    def send_pair(self):
        group = common.identifier()
        common.save(self.out / (group + ".send.json"), dict(id=group, ids=self.ids))
        self.q.sync()

    def stop_request(self, uid, run):
        req = dict(self.request(ids=[uid]), action="stop")
        req["entries"][0]["runID"] = run
        return req

    def test_withdraw_before_send_arrives_waits_then_only_detaches_one_item(self):
        # 手机先写发送清单再写撤销。增量传输可能先让后者可见。
        import sends
        a, b = self.ids
        req = dict(self.request(ids=[a]), action="withdraw")
        req["entries"][0]["state"] = "sent"
        self.submit(req)
        self.assertEqual(self.report(a)["state"], "draft")
        self.send_pair()
        self.assertEqual(self.report(a)["state"], "withdrawn")
        self.assertEqual(sends.pending(self.q), [b])
        recycle.submit_mac(self.q, dict(self.request(ids=[a]), action="resend"))
        self.q.sync()
        self.assertEqual(set(sends.pending(self.q)), set(self.ids))
        self.assertEqual(self.report(a)["trashVersion"], 2)
        with self.assertRaises(common.Problem):
            recycle.change(self.q, req, 10)

    def test_queued_delete_restore_and_cancel_last_before_wake(self):
        import sends, controls
        self.send_pair()
        a, b = self.ids
        batch = sends.allocate(self.q, self.ids)
        batch["nativeAttempt"] = common.identifier()
        self.submit(self.request(ids=[a]))
        self.assertEqual(batch["revisions"], {b: 1})
        self.assertEqual(sends.active(self.q), batch)
        self.assertEqual(self.q.data["trash"][a]["report"]["state"], "withdrawn")
        self.submit(self.request(True, [a]))
        self.assertEqual(sends.pending(self.q), [b])
        recycle.submit_mac(self.q, dict(self.request(ids=[b]), action="withdraw"))
        self.assertIsNone(sends.active(self.q))
        self.assertTrue(batch["cancelled"])
        self.assertFalse(sends.pending(self.q))
        with self.assertRaises(sends.Refused):
            controls.send_control(self.q, dict(action="retry", send_id=batch["id"]), common.identifier())

    def test_mac_offline_delete_persists_before_next_phone_sync(self):
        import sends
        self.send_pair()
        with patch.object(self.device, "pull", side_effect=common.Problem("离线")):
            with self.assertRaisesRegex(common.Problem, "已保存"):
                recycle.submit_mac(self.q, self.request())
        self.q = workflow.Queue(self.device)
        self.q.sync()
        self.assertFalse(sends.pending(self.q))
        self.assertEqual(set(self.q.data["trash"]), set(self.ids))
        for uid in self.ids:
            self.assertIn("deletedAt", common.read(self.phone / "in" / (uid + ".json")))

    def test_claim_beats_delete_stop_revokes_late_mcp_writes(self):
        import sends, controls
        self.send_pair()
        a, b = self.ids
        stale = self.request(ids=[a])
        batch = sends.allocate(self.q, self.ids)
        sid, owner = batch["id"], common.identifier()
        sends.take(self.q, batch, owner)
        self.submit(stale)
        self.assertEqual(self.report(a)["state"], "working")
        with self.assertRaises(common.Problem):
            recycle.submit_mac(self.q, self.stop_request(a, common.identifier()))
        # 已答复的一项保持原状，另一项撤销写入资格后才可以删除。
        sends.resolve(self.q, {"id": b, "send_id": sid, "as": "answered", "note": "原答复"}, owner)
        self.submit(self.stop_request(a, sid))
        self.assertEqual(self.report(a)["state"], "stopped")
        self.assertEqual(self.report(b)["state"], "answered")
        self.assertNotIn("mcpSend", self.q.rows[b])
        recycle.submit_mac(self.q, self.request(ids=[a]))
        with self.assertRaises(sends.Refused):
            sends.resolve(self.q, {"id": a, "send_id": sid, "as": "answered", "note": "迟到"}, owner)
        with self.assertRaises(sends.Refused):
            controls.send_control(self.q, dict(action="retry", send_id=sid), owner)
        self.assertEqual(self.report(b)["rounds"][0]["reply"], "原答复")

    def test_local_mac_stop_under_execution_lock_then_phone_delete(self):
        self.send_pair()
        a, b = self.ids
        def execute(target, rows, check_stop):
            run = self.report(a)["operationID"]
            with self.assertRaises(common.Problem):
                recycle.signal_local(target.root, self.stop_request(a, common.identifier()))
            self.assertTrue(recycle.signal_local(target.root, self.stop_request(a, run)))
            check_stop()
            self.fail("执行器应中断")
        with common.exclusive(), patch.object(workflow.agent, "resolve", side_effect=execute):
            self.q.run()
        self.assertFalse(list(self.device.root.glob("stop-*.json")))
        self.assertEqual([self.report(i)["state"] for i in self.ids], ["stopped"] * 2)
        self.submit(self.request(ids=[a]))
        self.assertIn(a, self.q.data["trash"])
        self.assertEqual(self.report(b)["state"], "stopped")

    def test_phone_stop_at_last_write_check_preserves_original(self):
        self.send_pair()
        a = self.ids[0]
        def execute(target, rows, check_stop):
            req = self.stop_request(a, self.report(a)["operationID"])
            common.save(self.out / (req["id"] + ".trash.json"), req)
            check_stop(final=True)
            self.fail("停止后不能写回源码")
        with patch.object(workflow.agent, "resolve", side_effect=execute):
            self.q.run()
        self.assertEqual(self.report(a)["state"], "stopped")
        self.assertNotIn("operationID", self.report(a))
        self.assertEqual(self.source.read_text(), "let original = 1\n")
        recycle.submit_mac(self.q, self.request(ids=[a]))
        self.assertIn(a, self.q.data["trash"])

    def test_old_stop_cannot_interrupt_handover_on_same_send_id(self):
        import sends
        self.send_pair()
        batch = sends.allocate(self.q, self.ids)
        sends.take(self.q, batch, common.identifier())
        stale = self.stop_request(self.ids[0], batch["id"])
        owner = common.identifier()
        sends.take(self.q, batch, owner, takeover=True)
        self.submit(stale)
        self.assertEqual(sends.active(self.q)["owner"], owner)
        self.assertEqual(self.report(self.ids[0])["state"], "working")

    def test_bulk_withdraw_rejects_partial_conflict_then_keeps_returned_note(self):
        import sends
        self.send_pair()
        a, b = self.ids
        request = dict(self.request(), action="withdraw")
        row = self.q.rows[b]
        row["report"].update(state="answered", rounds=[dict(number=1, reply="原回复", result="answered", installID="")])
        workflow.decide(row, "return", 1, "改成蓝色")
        with self.assertRaises(common.Problem):
            recycle.submit_mac(self.q, request)
        self.assertEqual(set(sends.pending(self.q)), {a, b})
        self.submit(dict(self.request(), action="withdraw"))
        self.assertFalse(sends.pending(self.q))
        self.assertEqual(self.report(b)["state"], "withdrawn")
        recycle.submit_mac(self.q, self.request())
        self.submit(self.request(True))
        self.assertFalse(sends.pending(self.q))
        self.submit(dict(self.request(ids=[b]), action="resend"))
        self.assertEqual(sends.pending(self.q), [b])
        self.assertEqual(self.q.rows[b]["pending"], "改成蓝色")
        self.assertEqual(self.report(b)["rounds"][0]["reply"], "原回复")
