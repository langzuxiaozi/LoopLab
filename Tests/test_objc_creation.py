"""实验性 OC AST：真实 libclang 解析；无 UIKit / Xcode 设备要求。
使用 pip 安装 clang 绑定并指定匹配的 LOOPLAB_LIBCLANG。
"""
import hashlib
import os
from pathlib import Path
import sys
import shlex
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import common
import objc_creation
import objc_sites
import source_locations
import instrument
import target_scope
import workflow

try:
    from clang import cindex
except ImportError:
    cindex = None

STUB = b"""__attribute__((objc_root_class))
@interface NSObject
+ (instancetype)new;
+ (instancetype)alloc;
- (instancetype)init;
@end
@interface UIView : NSObject
@end
@interface UILabel : UIView
@end
@interface Controller : NSObject
- (void)load;
@end
@implementation Controller
- (void)load {
    UILabel *title = [UILabel new];
    UILabel *detail = [[UILabel alloc] init];
    NSObject *unrelated = [NSObject new];
    UILabel *a = [UILabel new], *b = [UILabel new];
    #define MAKE_LABEL [UILabel new]
    UILabel *macro = MAKE_LABEL;
    if (1) {
        UILabel *same = [UILabel new];
    }
    if (0) {
        UILabel *same = [UILabel new];
    }
}
@end
"""
# GNUstep 2 使 Linux 上的最小声明支持 ARC，但与 Apple 的 Mach-O 格式不兼容。
# Mac 采用目标默认的 Apple 运行时。保留最后一项为 ARC 开关，便于用 ARGS[:-1] 复测 MRC。
ARGS = ["-x", "objective-c"]
if sys.platform != "darwin":
    ARGS.append("-fobjc-runtime=gnustep-2.0")
ARGS.append("-fobjc-arc")

@unittest.skipIf(cindex is None, "optional libclang bindings not installed")
class CreationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = Path("Home.m")
        self.file = self.root / self.path
        self.file.write_bytes(STUB)
        self.install = common.identifier()

    def make(self, raw=STUB):
        return objc_creation.transform(self.path, raw, self.file, ARGS)

    def test_only_known_root_class_attribute_can_be_ignored(self):
        class MissingKind:
            @property
            def kind(self):
                raise ValueError("unrecognized cursor")
        cursor = MissingKind()
        cursor._kind_id = 431
        self.assertIsNone(objc_creation._kind(cursor))
        cursor._kind_id = 9999
        with self.assertRaises(common.Problem):
            objc_creation._kind(cursor)

    def test_ast_real_parse_and_scope(self):
        mapped, index, definitions = self.make()
        self.assertEqual(len(index), 2)
        self.assertEqual({e["token"] for e in index.values()}, {"title", "detail"})
        self.assertEqual(len(mapped), len(STUB))
        self.assertEqual([i for i,b in enumerate(mapped) if b == 10], [i for i,b in enumerate(STUB) if b == 10])
        self.assertEqual(self.file.read_bytes(), STUB)
        self.assertIn(b"NSObject *unrelated", mapped)
        self.assertIn(b"UILabel *macro = MAKE_LABEL;", mapped)
        self.assertIn(b"UILabel *a = [UILabel new], *b", mapped)
        self.assertIn(b"UILabel *same", mapped)

    def test_transformed_source_parses_under_arc_and_mrc(self):
        mapped, index, definitions = self.make()
        header = objc_sites.write_header(self.root,index,hashlib.sha256(),definitions)
        # 真实前端重新解析注入后的语句；确认原变量仍在作用域中。
        with_use = mapped.replace(b"    NSObject *unrelated", b"    (void)title; (void)detail;\n    NSObject *unrelated")
        for flags in (ARGS, ARGS[:-1]):
            tu = cindex.Index.create().parse(str(self.file), args=flags+["-imacros",str(header)],
                                             unsaved_files=[(str(self.file),with_use)])
            self.assertEqual([str(d) for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error], [])
        self.assertEqual(header.read_bytes().count(b"LoopLabBindCreation(LOOPLAB"), 2)
        self.assertNotIn(b"accessibilityIdentifier", mapped)

    def test_lookup_and_stale_version(self):
        _, index, _ = self.make()
        site, entry = next((s,e) for s,e in index.items() if e["token"]=="title")
        common.save(self.root/"sources"/(self.install+".json"),dict(version=2,sites=index))
        element=dict(identifier=entry["parts"][0],label="",role="UILabel",site=site)
        ticket=dict(id="t",installID=self.install,elements=[element])
        result=source_locations.locate(self.root,[ticket],{self.path:STUB.decode()})["t"]
        self.assertEqual((result[0]["kind"],result[0]["match"],result[0]["line"]),("exact","creation",16))
        self.assertEqual(source_locations.locate(self.root,[ticket],{self.path:"\n"+STUB.decode()})["t"],[])
        new_mapped,new_index,_=self.make(b"\n"+STUB)
        new_site,next_entry=next((s,e) for s,e in new_index.items() if e["token"]=="title")
        self.assertNotEqual(site,new_site)
        self.assertEqual(entry["parts"],next_entry["parts"])
        element["identifier"]="llobjc."+"a"*20
        self.assertEqual(source_locations.locate(self.root,[ticket],{self.path:STUB.decode()})["t"],[])

    def test_duplicate_template_is_ambiguous(self):
        _, index, _ = self.make()
        site, entry = next(iter(index.items()))
        common.save(self.root/"sources"/(self.install+".json"),dict(version=2,sites=index))
        ticket=dict(id="t",installID=self.install,elements=[dict(identifier=entry["parts"][0],label="",role="UIKit · 重复实例",site=site)])
        hits=source_locations.locate(self.root,[ticket],{self.path:STUB.decode()})["t"]
        self.assertEqual(hits[0]["kind"],"ambiguous")

    def test_bad_context_rejected(self):
        with self.assertRaises(common.Problem):
            self.make(STUB.replace(b"UILabel *title", b"MissingClass *title"))

    def test_scoped_build_flags_and_original_unchanged(self):
        cache = self.root / "cache"
        selected = {self.path: STUB.decode()}
        config = dict(project=str(self.root), sourceRoot=str(self.root))
        settings = dict(LOOPLAB_SCOPE="iphoneos_App_Host")
        manifest = self.root / "arguments.json"
        common.save(manifest, {str(self.path): ARGS})
        # No actual Xcode: exercise the existing VFS/Clang flag generation seam.
        with patch.object(instrument, "edit_root", return_value=self.root), \
             patch.object(target_scope, "scoped_sources", return_value=selected), \
             patch.dict(os.environ, LOOPLAB_OBJC_AST_ARGUMENTS=str(manifest)):
            flags = instrument.swift_flags(config, settings, cache, self.install)
            self.assertTrue(any("-ivfsoverlay" in flag for flag in flags))
            self.assertEqual(self.file.read_bytes(), STUB)
            index = common.read(cache / "sources" / (self.install + ".json"))
            self.assertEqual(len(index["sites"]), 2)
            self.assertEqual((cache / "mapped" / self.path).stat().st_size, len(STUB))
            # 不使用 unsaved_files，实际通过 VFS + -imacros 解析原路径。
            compiler = next(flag.split("=",1)[1] for flag in flags if flag.startswith("LL_CLANG_"))
            tu = cindex.Index.create().parse(str(self.file), args=ARGS+shlex.split(compiler))
            self.assertEqual([str(d) for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error], [])
            calls = [node for node in tu.cursor.walk_preorder()
                     if node.spelling == "LoopLabBindCreation" and node.kind == cindex.CursorKind.CALL_EXPR]
            self.assertEqual(len(calls), 2)
            first = flags
            flags = instrument.swift_flags(config, settings, cache, common.identifier())
            self.assertEqual(first, flags)

    def test_manual_proof_required_for_creation(self):
        _, index, _ = self.make()
        site, entry = next(iter(index.items()))
        common.save(self.root/"sources"/(self.install+".json"),dict(version=2,sites=index))
        uid = common.identifier()
        from types import SimpleNamespace
        t = SimpleNamespace(root=self.root, local=self.root)
        item=dict(ticket=dict(id=uid,elements=[dict(identifier=entry["parts"][0],site=site)]))
        last=dict(number=1,installID=self.install)
        file=self.root/f"{uid}.1.match.json"
        proof=dict(id=uid,number=1,installID=self.install,identifier=entry["parts"][0],site=site)
        common.save(file,proof)
        self.assertFalse(workflow.confirm_frame(t,item,last))
        common.save(file,dict(proof,manual=True))
        self.assertTrue(workflow.confirm_frame(t,item,last))

    def test_macro_selector_and_shadowed_local_are_skipped(self):
        raw = STUB.replace(b"    UILabel *title", b"#define new alloc\n    UILabel *title")
        raw = raw.replace(b"    UILabel *detail", b"#undef new\n    UILabel *detail")
        raw = raw.replace(b"    if (1) {", b"    if (1) {\n        int detail = 0;")
        self.assertEqual(self.make(raw), (raw, {}, {}))

    def test_manifest_and_scope(self):
        manifest = self.root / "arguments.json"
        common.save(manifest, {"Other.m": ARGS})
        with patch.dict(os.environ, LOOPLAB_OBJC_AST_ARGUMENTS=str(manifest)), \
             patch.object(objc_creation, "transform", side_effect=AssertionError):
            self.assertFalse(objc_sites.maps(self.root, {self.path: STUB.decode()},
                self.root / "mapped", {}, [], hashlib.sha256(), ast_arguments=objc_creation.configured()))
            del os.environ["LOOPLAB_OBJC_AST_ARGUMENTS"]
            self.assertIsNone(objc_creation.configured())

    def test_reject_extra_inputs_and_driver_options(self):
        for extra in (["Other.m"], ["-MF", "output"], ["-Xclang", "-load"], ["@flags"],
                      ["-fplugin=plugin"], ["--config=options"], ["-x", "c++"], ["-I"]):
            with self.subTest(extra=extra), self.assertRaises(common.Problem):
                objc_creation.declarations(self.path, STUB, self.file, ARGS + extra)

    def test_business_id_with_internal_prefix_and_repeated_proof(self):
        from types import SimpleNamespace
        uid = common.identifier()
        target = SimpleNamespace(root=self.root, local=self.root)
        key, site = "llobjc." + "b" * 20, "e" * 16
        entry = dict(parts=[key], language="objc")
        common.save(self.root/"sources"/(self.install+".json"), dict(version=2, sites={site: entry}))
        element = dict(identifier=key, site=site, role="UILabel")
        item = dict(ticket=dict(id=uid, elements=[element]))
        last = dict(number=1, installID=self.install)
        file = self.root/f"{uid}.1.match.json"
        proof = dict(id=uid, number=1, installID=self.install, identifier=key, site=site)
        common.save(file, proof)
        self.assertTrue(workflow.confirm_frame(target, item, last))
        common.save(file, dict(proof, manual=True))
        for role in ("UIKit · 重复实例", "UIKit · 创建 · UILabel"):
            element["role"] = role
            self.assertFalse(workflow.confirm_frame(target, item, last))

    def test_synthesized_ivars_keep_scope_and_parse_in_arc_and_mrc(self):
        raw = STUB.replace(b"- (void)load;", b"""@property (nonatomic, strong) UILabel *nameLabel;
@property (nonatomic, strong) UILabel *priceLabel;
- (void)load;""").replace(b"    UILabel *title =", b"""    _nameLabel = [UILabel new];
    _priceLabel = [[UILabel alloc] init];
    UILabel *title =""")
        for flags in (ARGS, ARGS[:-1]):
            mapped, entries, definitions = objc_creation.transform(self.path, raw, self.file, flags)
            ivars = [e for e in entries.values() if e.get("ivar")]
            self.assertEqual({e["token"] for e in ivars}, {"_nameLabel", "_priceLabel"})
            self.assertEqual(len(raw), len(mapped))
            for entry in ivars:
                self.assertEqual(entry["column"], 5)
                self.assertTrue(raw.splitlines()[entry["line"]-1][4:].startswith(entry["token"].encode()))
            header = objc_sites.write_header(self.root, entries, hashlib.sha256(), definitions)
            tu = cindex.Index.create().parse(str(self.file), args=flags+["-imacros",str(header)],
                                             unsaved_files=[(str(self.file),mapped)])
            self.assertEqual([str(d) for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error], [])
            self.assertEqual(sum(n.spelling == "LoopLabBindCreation" and n.kind == cindex.CursorKind.CALL_EXPR
                                 for n in tu.cursor.walk_preorder()), 4)

    def test_ivar_excludes_shadowed_assignment_macros_and_duplicates(self):
        raw = STUB.replace(b"- (void)load;", b"""@property (nonatomic, strong) UILabel *titleLabel;
- (void)load;""")
        for case in (b"UILabel *_titleLabel;\n    _titleLabel = [UILabel new];",
                     b"_titleLabel = [UILabel new];\n    _titleLabel = [UILabel new];",
                     b"self.titleLabel = [UILabel new];",
                     b"if (1) _titleLabel = [UILabel new];",
                     b"#define new alloc\n    _titleLabel = [UILabel new];\n    #undef new"):
            with self.subTest(case=case):
                _, entries, _ = self.make(raw.replace(b"    UILabel *title =", b"    "+case+b"\n    UILabel *title ="))
                self.assertEqual({e["token"] for e in entries.values()}, {"title", "detail"})
