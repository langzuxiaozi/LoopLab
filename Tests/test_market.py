"""独立临时工作台验证混编定位、身份、传输和连接更新，绝不读写本人手机队列。"""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]/"Tools"
sys.path.insert(0,str(TOOLS))
import common
import instrument
import observations
import objc_sites
import sends
import source_locations
import target_scope
import transfer


class MarketTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.build=common.identifier()

    def test_objc_instance_and_digest(self):
        path=Path("Product.m")
        text=('/*\nname.accessibilityIdentifier = @"hidden";\n*/\n'
              '  name.accessibilityIdentifier = [@"goods." stringByAppendingString:sku];\n')
        mapped,sites=objc_sites.transform(path,text.encode())
        self.assertEqual(len(sites),1)
        self.assertEqual(mapped.count(b"stringByAppendingString"),1)
        site=next(iter(sites))
        data=dict(version=2,sites=sites)
        common.save(self.root/"sources"/(self.build+".json"),data)
        for value in ("goods.","goods.a/b","other.mist"):
            self.assertIsNone(source_locations.verified_site(data,site,value))
        ticket=dict(id="x",installID=self.build,elements=[dict(site=site,identifier="goods.mist",label="")])
        exact=source_locations.locate(self.root,[ticket],{path:text})["x"][0]
        self.assertEqual((exact["kind"],exact["line"],exact["column"]),("exact",4,8))
        # 文件变化后旧摘要不能继续作为精确证据，但可以按动态标识的固定前缀查找候选。
        stale = source_locations.locate(self.root, [ticket], {path: "\n" + text})["x"]
        self.assertEqual([(item["kind"], item["match"], item["line"]) for item in stale],
                         [("candidate", "identifierTemplate", 5)])

    def test_objc_offsets_survive_multibyte_comments_and_conditional_compilation(self):
        # 最短赋值、动态拼接和不同换行混排，确保后续每个指令的起始字节都与原文一致。
        raw = ('// 中文和表情 🍊\r\n'
               'a.accessibilityIdentifier=@"ok";\r\n'
               '#if SIMULATOR_BUILD\n'
               '\tbutton.accessibilityIdentifier = [@"item." stringByAppendingString:key]; // 标题\r\n'
               '#else\n#pragma mark - 界面\n#endif\n').encode()
        mapped, entries = objc_sites.transform(Path("Home.m"), raw)
        self.assertEqual(len(entries), 2)
        self.assertEqual(len(mapped), len(raw))
        for token in (b"#if", b"#else", b"#pragma", b"#endif", "// 标题".encode()):
            self.assertEqual(mapped.index(token), raw.index(token))
        self.assertEqual([i for i, b in enumerate(mapped) if b in (10, 13)],
                         [i for i, b in enumerate(raw) if b in (10, 13)])
        self.assertEqual(mapped.count(b"stringByAppendingString"), 1)
        self.assertNotIn(b"LoopLabBindView", mapped)
        header = objc_sites.write_header(self.root, entries, hashlib.sha256()).read_bytes()
        # -imacros 会忽略头文件中的普通声明。绑定入口的声明和调用都必须在同一条宏中。
        self.assertTrue(all(line.startswith(b"#") for line in header.splitlines()))
        binding = next(line for line in header.splitlines() if line.startswith(b"#define LOOPLAB_OBJC_SET_AND_BIND("))
        self.assertLess(binding.index(b"extern void LoopLabBindView("), binding.index(b"(v).accessibilityIdentifier"))
        self.assertLess(binding.index(b"(v).accessibilityIdentifier"), binding.index(b"LoopLabBindView(LOOPLAB_OBJC_VIEW_PTR"))
        for site in entries:
            name = b"LLB_" + site.encode()
            self.assertIn(name + b"(", mapped)
            self.assertIn(b"#define " + name + b"(", header)
            self.assertIn(b'"' + site.encode() + b'"', header)

    def test_unsafe_or_oversized_replacement_preserves_original_and_static_candidate(self):
        path = Path("List.m")
        text = 'v.accessibilityIdentifier=@"row.id";\n'
        raw = text.encode()
        # 模拟宏名在将来扩展后超出最短语句的空间，不允许截断参数或写入虚假 site。
        with patch.object(objc_sites, "_macro", return_value=b"LONG_MACRO_" * 8):
            self.assertEqual(objc_sites.transform(path, raw), (raw, {}))
        unsafe = (b'super.accessibilityIdentifier=@"unsafe";\n'
                  b'#define SET_ID \\  \r\nv.accessibilityIdentifier=@"macro";\r\n'
                  b'self.\nlabel.accessibilityIdentifier=@"nested";\n')
        self.assertEqual(objc_sites.transform(path, unsafe), (unsafe, {}))
        ticket = dict(id="x", elements=[dict(identifier="row.id", label="")])
        found = source_locations.locate(self.root, [ticket], {path: text})["x"]
        self.assertEqual([(item["kind"], item["match"]) for item in found], [("candidate", "identifier")])

    def test_only_scoped_clang_receives_temporary_header_and_header_affects_cache(self):
        folder, build = self.root / "Host", self.root / "cache"
        folder.mkdir()
        path = Path("List.m")
        raw = b'cell.accessibilityIdentifier=@"item.tag";\n#if DEBUG\n#endif\n'
        (folder / path).write_bytes(raw)
        config = dict(project=str(self.root), sourceRoot=str(folder))
        selected = {path: raw.decode()}
        settings = dict(LOOPLAB_SCOPE="iphoneos_App_Host", GCC_PRECOMPILE_PREFIX_HEADER="YES",
                        GCC_PREFIX_HEADER="Host/Host-Prefix.pch")
        with patch.object(target_scope, "scoped_sources", return_value=selected):
            def arguments():
                flags = instrument.swift_flags(config, settings, build, common.identifier())
                return dict(flag.split("=", 1) for flag in flags)
            args = arguments()
            key = "LL_CLANG_" + settings["LOOPLAB_SCOPE"]
            # Xcode 会在 OTHER_CFLAGS 之后添加自己的 -include Host-Prefix.pch。
            # 这里不能抢占第一项，也不能通过禁用预编译或替换业务前缀头来规避问题。
            self.assertIn(f'-imacros "{build / "LoopLabObjCSites.h"}"', args[key])
            self.assertNotIn("-include", args[key])
            self.assertNotIn("GCC_PRECOMPILE_PREFIX_HEADER", args)
            self.assertNotIn("GCC_PREFIX_HEADER", args)
            self.assertEqual(args["OTHER_CFLAGS"], "$(inherited) $(LL_CLANG_$(LOOPLAB_SCOPE))")
            self.assertEqual(args, arguments())
            self.assertEqual((folder / path).read_bytes(), raw)
            self.assertEqual((build / "mapped" / path).stat().st_size, len(raw))
            # 只改变宏生成器版本的摘要，缓存标志必须变化，不能依赖安装 UUID。
            original = objc_sites.write_header
            def changed_header(root, entries, digest):
                digest.update(b"new header implementation")
                return original(root, entries, digest)
            with patch.object(objc_sites, "write_header", side_effect=changed_header):
                self.assertNotEqual(arguments()[key], args[key])
            selected[path] = 'super.accessibilityIdentifier=@"skip";\n'
            self.assertEqual(arguments(), {})

    def test_objc_unproven_context(self):
        src=(b'#define TEST \\\nname.accessibilityIdentifier = @"hidden";\n'
             b'view.title.accessibilityIdentifier = @"skip";\n'
             b'name.accessibilityIdentifier = foo();\n')
        self.assertEqual(objc_sites.transform(Path("X.m"),src),(src,{}))

    def test_only_registered_fields(self):
        spec=self.root/"profile.json"
        common.save(spec,dict(events={"store":["open"]}))
        _,events=target_scope.permissions(spec)
        with patch.object(target_scope,"policy",return_value={"events":events}):
            value=dict(trail=[],hierarchy=["UILabel"],logs=[dict(kind="open",secondsAgo=2)])
            self.assertTrue(observations.valid(value,{}))
            for event in ("open coupon","editor_focus","open\n"):
                value["logs"][0]["kind"]=event
                self.assertFalse(observations.valid(value,{}))
        common.save(spec,dict(events={"store":["*"]}))
        self.assertRaises(common.Problem,target_scope.permissions,spec)

    def test_real_target_membership(self):
        import source_scope
        project=TOOLS.parent/"Market"
        root=project/"Market"
        files=source_scope.Sources(root,mixed=True)
        args = (project/"Market.xcodeproj", "Market", root, files, "Market/Bridge.h")
        if sys.platform == "linux":
            compiler = shutil.which("swift")
            if not compiler:
                self.skipTest("Linux 需安装 Swift Foundation 才能读取真实 PBX 工程")
            def convert(command):
                self.assertEqual(command, ["/usr/bin/plutil", "-convert", "json", "-o", "-",
                                           args[0]/"project.pbxproj"])
                return subprocess.check_output([compiler, Path(__file__).with_name("ReadPBX.swift"),
                                                command[-1]], text=True, timeout=90)
            with patch.object(common, "command", side_effect=convert):
                names = target_scope.membership(*args)
        else:
            names = target_scope.membership(*args)
        self.assertEqual(set(names),{"Application.swift","Storefront.swift","MarketGridController.m",
                                     "ProductController.m","Bridge.h","ShopControllers.h"})

    def test_delta_disconnect_hash_and_identity(self):
        remote=self.root/"remote"
        out=remote/"out"
        out.mkdir(parents=True)
        calls=[]
        def copy(direction,src,dest):
            calls.append(src)
            shutil.copyfile(self.root/src,dest)
        device=SimpleNamespace(root=self.root,local=self.root/"local",_copy=copy)
        device.local.mkdir()
        attempt=dict(id=self.build,identity={"main":"one","resources":"two","debug":"three"})
        ready=out/"ready.txt"
        ready.write_text(self.build)
        name=common.identifier()+".json"
        data=out/name
        data.write_text('{"id":1}')
        def publish():
            files={p.name:dict(size=p.stat().st_size,sha256=transfer.digest(p)) for p in out.iterdir()}
            common.save(remote/"sync.json",dict(build=self.build,identity=attempt["identity"],files=files))
        def pull():
            calls.clear()
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                transfer.pull(device,attempt,"remote",Path(tmp))
        publish()
        pull()
        self.assertEqual(len(calls),3)
        pull()
        self.assertEqual(calls,["remote/sync.json"])
        data.write_text('{"id":2}')
        publish()
        data.write_text('{"id":3}')
        self.assertRaises(common.Problem,pull)
        self.assertEqual(common.read(device.local/name)["id"],1)
        publish()
        pull()
        self.assertEqual(len(calls),2)
        self.assertEqual(common.read(device.local/name)["id"],3)
        (device.local/name).write_text('{"id":4}')
        pull()
        self.assertEqual(common.read(device.local/name)["id"],3)
        for key in attempt["identity"]:
            attempt["identity"][key]+="x"
            self.assertRaises(common.Problem,pull)
            self.assertEqual(len(calls),1)
            attempt["identity"][key]=attempt["identity"][key][:-1]
        # 删除意图与其他附件走相同的签名和增量摘要检查。
        intent=common.identifier()+".trash.json"
        common.save(out/intent,dict(restore=False,entries=[]))
        publish()
        pull()
        self.assertEqual(calls,["remote/sync.json","remote/out/"+intent])
        pull()
        self.assertEqual(calls,["remote/sync.json"])
        manifest=common.read(remote/"sync.json")
        manifest["files"]["../escape"]=manifest["files"][name]
        self.assertRaises(common.Problem,transfer._validate,manifest,attempt)

    def test_separate_arrivals(self):
        # 首项退回时仍有同轮在验收，第二项到达后合并两项，接受和其他清单都不进入本批。
        def row(created,state="sent",group="set"):
            return dict(submission=group,ticket=dict(created=created),returnedAt=10,
                        report=dict(rounds=[{}],state=state))
        rows={"a":row(1),"b":row(2,"review"),"c":row(3,"accepted"),"d":row(4,group="other")}
        q=SimpleNamespace(rows=rows,mcp=dict(autoWake=True,native=True,bound=common.identifier()))
        with patch("management.preferences",return_value=dict(connected=True,reuse_conversation=True,agent="codex")), \
                patch("sends.commit"),patch("sends.time.time",return_value=16):
            sends.notify_bound(q)
            self.assertIsNone(sends.active(q))
            rows["b"]["report"]["state"]="sent"
            sends.notify_bound(q)
            self.assertEqual(sends.active(q)["revisions"],{"a":2,"b":2})

    def test_update_in_live_stdio(self):
        # 与真实客户端相同的管道，不重启进程。连续请求只初始化一次，跨版本保留临时身份。
        for p in TOOLS.glob("*.py"):
            shutil.copyfile(p,self.root/p.name)
        env=dict(os.environ,LOOPLAB_DATA=str(self.root/"data"),PYTHONDONTWRITEBYTECODE="1")
        script="""
import common, os, mcp_release, mcp_stdio, pathlib
c=dict(project="sample",sourceRoot="app",bundle="app")
common.save(common.CONFIG,c)
root=common.storage(c)
common.save(root/"development.json",dict(version=1,scope=c))
os.environ['LOOPLAB_NATIVE_SCOPE']=root.name
def serve_test():
    import io,json
    def input_lines():
        yield dict(method="initialize",params=dict(protocolVersion="2025-06-18"),id=1)
        yield dict(method="notifications/initialized")
        file=pathlib.Path('mcp_stdio.py')
        old=file.read_text()
        new=old.replace('if method == "ping":','if method == "ping": return dict(key=self.temporary, ready=self.ready, value=9)\\n        if False:')
        file.write_text(new)
        yield dict(method="ping",id=2)
        mcp_release.publish()
        yield dict(method="ping",id=3)
        file.write_text(old)
        mcp_release.publish()
        file.write_text(new+'\\n')
        yield dict(method="ping",id=4)
        file.write_text(old.replace('self.native = bool','self.native = False and bool'))
        mcp_release.publish()
        yield dict(method="ping",id=5)
    class Pipe:
        lines=input_lines()
        def readline(self,*args):
            req=next(self.lines,None)
            return (json.dumps(dict(req,jsonrpc="2.0"))+'\\n').encode() if req else b''
    result=io.BytesIO()
    mcp_stdio.serve(Pipe(),result)
    messages=[json.loads(s)['result'] for s in result.getvalue().splitlines()]
    assert messages[1]=={} and messages[2]['value']==9 and messages[2]['ready']
    assert messages[2]==messages[3]==messages[4]
serve_test()
"""
        subprocess.run([sys.executable,"-B","-Werror","-c",script],cwd=self.root,env=env,check=True,timeout=20)
