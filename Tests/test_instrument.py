"""构建、路由及复拍边界，单元验证不访问设备或模型。"""
from pathlib import Path
import hashlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"Tools"))
import common
import instrument
import target
import workflow


class InstrumentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.c = dict(platform="device",device="test",project=str(self.root),
                      bundle="dev.looplab.sample.voyage",target="Voyage",
                      container=str(common.ROOT/"Voyage/Voyage.xcworkspace"))
        self.host = target.Target(self.c)
        self.host.root = self.root
        self.host.local = self.root/"captures"
        self.uid = common.identifier()
        self.build = common.identifier()

    def test_resume_is_opt_in_for_one_application(self):
        good = "v1.walk.lotus.longjing.tips"
        self.assertEqual(instrument.resume_argument(self.c,good),"voyage-browse="+good)
        for k in ("container","target","bundle"):
            self.assertEqual(instrument.resume_argument(dict(self.c,**{k:"other"}),good),"")
        for value in ("//pay/now","--other arg", "ABC\nBAD", "."*181, [], None, 22):
            self.assertEqual(instrument.resume_argument(self.c,value),"")

    def test_device_launch_passes_one_positional_address(self):
        arg = "voyage-browse=v1.reverse.arch"
        with patch.object(self.host,"_device") as device:
            self.host.launch(self.root/"App.app",arg)
            self.assertEqual(device.call_args.args[0],["process","launch","--terminate-existing",self.c["bundle"],arg])

    def test_one_install_uses_earliest_supported_page_even_when_answers_are_reversed(self):
        q = workflow.Queue(self.host)
        # 旧版遇到多个地址会丢弃所有启动参数。新版按手机创建时间而非模型答复顺序选择。
        for routes,expected in [(["a","b"],"a"),([None,"b"],"b"),(["a","a"],"a"),([None,None],None)]:
            rows = [dict(ticket=dict(id=common.identifier(),browse=key,created=i)) for i,key in enumerate(routes)]
            with patch.object(self.host,"install",side_effect=common.Problem("stop")) as install:
                with self.assertRaises(common.Problem):
                    q.install(rows[::-1])
                self.assertEqual(install.call_count,1)
                self.assertEqual(install.call_args.kwargs.get("browse"),expected)

    def test_utf8_mapping_never_duplicates_interpolation(self):
        path = Path("多级/地点.swift")
        raw = 'Text("指南").accessibilityIdentifier( "place.\\(place.id)")\r\n'.encode()
        start = raw.index(b"accessibilityIdentifier")
        site = dict(start=start,end=raw.index(b"(" ,start),argument=raw.index(b'"place'),line=1,column=start+1,
                    parts=["place.", ""])
        data, mapping = instrument.transform(path,raw,[site],b"// end")
        key = next(iter(mapping))
        self.assertEqual(len(key),16)
        self.assertEqual(mapping[key]["sha256"],hashlib.sha256(raw).hexdigest())
        self.assertEqual(mapping[key]["file"],str(path))
        self.assertEqual(mapping[key]["parts"],["place.", ""])
        self.assertEqual(data.count(b"place.id"),1)
        self.assertIn(b"\r\n",data)
        with self.assertRaises(common.Problem):
            instrument.transform(path,raw,[dict(site,start=1)],b"")

    def test_lookalike_page_wrong_anchor_and_stale_capture_cannot_match(self):
        ticket = dict(id=self.uid, browse="v1.walk.lotus.longjing.tips",
                      elements=[dict(identifier="guide.nearby.longjing",site="1"*16)])
        last = dict(number=2,installID=self.build)
        proof = dict(last, id=self.uid, browse=ticket["browse"],identifier="guide.nearby.longjing",site="a"*16)
        dest = self.host.local/(self.uid+".2.match.json")
        common.save(self.root/"sources"/(self.build+".json"),{proof["site"]:dict(line=30)})
        for changes in [dict(number=True),dict(number=1),dict(id="other"),dict(installID="other"),
                        dict(browse="v1.walk.lotus.arch.tips"),dict(identifier="guide.nearby.arch"),
                        dict(site="b"*16),dict(site="../bad")]:
            item = dict(ticket=ticket)
            common.save(dest,dict(proof,**changes))
            self.assertFalse(workflow.confirm_frame(self.host,item,last))
            self.assertNotIn("matched",item)
        common.save(dest,proof)
        item=dict(ticket=ticket)
        self.assertTrue(workflow.confirm_frame(self.host,item,last))
        self.assertEqual(item["matched"],proof)
