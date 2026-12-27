"""定位协议回归。使用临时源码、合成安装索引和真队列，不访问实际配置、手机或 Xcode。"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

if __package__:
    from .test_pipeline import PNG, Sandbox
else:
    from test_pipeline import PNG, Sandbox

import agent
import common
import inbox
import sends
import source_locations
import target
import workflow


class LocationTests(Sandbox):
    def setUp(self):
        super().setUp()
        common.save(common.CONFIG, self.config)
        self.boot()
        self.session = common.identifier()
        self.site = "a0123456789bcdef"
        self.element = dict(identifier="journey.route", label="今日行程", role="按钮",
                            rect=[0.1, 0.8, 0.8, 0.1], site=self.site)
        self.index = self.device.root / "sources" / (self.build + ".json")
        # 中文前缀保证 UTF-8 字节列与字符列不同，CRLF 确认摘要按原始源码字节计算。
        self.line = 'Text("今日行程").accessibilityIdentifier("journey.route")'
        self.original = "// 行程\r\n" + self.line + "\r\n"
        self.source.write_bytes(self.original.encode())
        self.column = self.line.encode().index(b"accessibilityIdentifier") + 1
        self.record = dict(file="App.swift", line=2, column=self.column,
                           sha256=hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.exact = dict(file="App.swift", line=2, column=self.column, elementIndex=0, kind="exact", match="site")

    def expect(self, op, state, **args):
        data, _ = inbox.dispatch("quare_" + op, args, self.session)
        self.assertEqual(data["state"], state, data)
        return data

    def locations(self, *elements):
        ticket = dict(id="demo", installID=self.build, elements=list(elements))
        return source_locations.locate(self.device.root, [ticket], agent.sources(self.project))["demo"]

    def test_wire_compatibility_optional_browse_and_element_limits(self):
        uid = self.write_ticket()
        ticket = common.read(self.out / (uid + ".json"))
        valid = lambda **changes: workflow.valid_ticket(dict(ticket, **changes), uid)
        self.assertTrue(valid())
        self.assertTrue(valid(elements=[self.element] * 6, browse="Trip~guide.place_1-2"))
        self.assertTrue(valid(elements=[dict(self.element, identifier="", label="")]))
        self.assertTrue(valid(elements=[dict(self.element, identifier="旅" * 160, label="游" * 120, role="图" * 80)],
                              browse="a" * 180))
        for invalid in ([], None, [self.element] * 7, {}, [0]):
            with self.subTest(elements=invalid):
                self.assertFalse(valid(elements=invalid))
        for invalid in ("", None, 34, "a/b", "a\n", "汉字", "a" * 181):
            with self.subTest(browse=invalid):
                self.assertFalse(valid(browse=invalid))
        for fields in (dict(identifier="i" * 161), dict(identifier=None), dict(label="x" * 121), dict(label="\ud800"),
                       dict(role="x" * 81), dict(role=""), dict(site="F" * 16), dict(site="0" * 15),
                       dict(site=None), dict(file="../App.swift"), dict(rect=[0, 0.1, True, 0.7]),
                       dict(rect=[0.01, 0, 1, 0.2]), dict(rect=[0, 0, 1, float("nan")])):
            with self.subTest(changes=fields):
                self.assertFalse(valid(elements=[dict(self.element, **fields)]))

    def test_no_guessing_from_legacy_text_or_path_fields(self):
        uid = self.write_ticket(context="按钮 id=journey.route label=今日行程", note="App.swift:2",
                                sourceLocations=[dict(file="../App.swift", line=42)])
        self.expect("inbox_sync", "pending")
        # 查旧票据无需扫描目录，手机传来的顶层 sourceLocations 不能进入响应。
        with patch.object(agent, "sources", side_effect=AssertionError("旧票据不应触发扫描")):
            shown, = self.expect("inbox_show", "shown", id=uid)["items"]
        claimed, = self.expect("inbox_next", "next", from_command=True)["items"]
        for item in (shown, claimed):
            self.assertEqual((item["elements"], item["sourceLocations"]), ([], []))

    def test_first_claim_reads_sources_once_and_show_never_mutates_audit(self):
        common.save(self.index, {self.site: self.record})
        first = self.write_ticket(elements=[self.element])
        second = self.write_ticket(elements=[self.element])
        self.expect("inbox_sync", "pending")
        with patch.object(agent, "sources", wraps=agent.sources) as scan, \
                patch.object(target.Target, "push") as push:
            claimed = self.expect("inbox_next", "next", from_command=True)
            scan.assert_called_once_with(self.project)
            push.assert_called_once()
        self.assertEqual(claimed["projectPath"], str(self.project))
        for item in claimed["items"]:
            self.assertEqual(item["elements"], [self.element])
            self.assertEqual(item["sourceLocations"], [self.exact])
        sid = claimed["send_id"]
        queue = self.device.root / "queue.json"
        audit = common.read(queue)["mcp"]["batches"][sid]["sourceLocations"]
        self.assertEqual(audit, {first: [self.exact], second: [self.exact]})
        before = queue.read_bytes()
        self.source.write_text("\n" + self.original)
        with patch.object(target.Target, "push", side_effect=AssertionError("查看和重连不得再次推送")):
            shown, = self.expect("inbox_show", "shown", id=first)["items"]
            self.assertEqual(queue.read_bytes(), before)
            expected = [dict(self.exact, line=3, kind="candidate", match="identifier")]
            self.assertEqual(shown["sourceLocations"], expected)
            again = self.expect("inbox_next", "next", send_id=sid)
        self.assertTrue(all(item["sourceLocations"] == expected for item in again["items"]))
        self.assertEqual(common.read(queue)["mcp"]["batches"][sid]["sourceLocations"][first], expected)

    def test_revised_ticket_uses_new_source_and_keeps_first_round_evidence(self):
        common.save(self.index, {self.site: self.record})
        page = "trip.day.2"
        uid = self.write_ticket(elements=[self.element], browse=page)
        self.expect("inbox_sync", "pending")
        first = self.expect("inbox_next", "next", from_command=True)["send_id"]
        self.expect("inbox_progress", "working", id=uid, send_id=first, files=["App.swift"])
        self.source.write_text("\n\n" + self.original.replace("今日行程", "查看路线"))

        def boot(_app, _route=""):
            # 与安装协议一致，只有新包返回自己的安装 ID，队列才能接收该轮复拍。
            build = common.read(self.device.root / "attempt.json")["id"]
            (self.out / "ready.txt").write_text(build)

        settings = dict(PRODUCT_BUNDLE_IDENTIFIER=self.device.bundle, FULL_PRODUCT_NAME="Cart.app")
        with patch.object(target, "settings", return_value=settings), \
                patch.object(target, "compile_overlay", return_value=self.root / "Cart.app"), \
                patch.object(target.Target, "launch", side_effect=boot):
            reply = self.expect("inbox_resolve", "closed", id=uid, send_id=first, revision=1, files=["App.swift"],
                                note="调整按钮标题", **{"as": "fixed"})
        # 安装、复拍和源码快照独立校验。只有与本轮真实回执、页面和首元素一致的证明才能更新定位。
        build = reply["installID"]
        site = "babecafe00000001"
        changed = self.source.read_bytes().splitlines()[3]
        column = changed.index(b"accessibilityIdentifier") + 1
        updated = dict(self.record, line=4, column=column, sha256=hashlib.sha256(self.source.read_bytes()).hexdigest())
        common.save(self.index.with_name(build + ".json"), {site: updated})
        (self.out / f"{uid}.1.after.png").write_bytes(PNG)
        self.expect("inbox_sync", "closed")
        self.assertEqual(self.report(uid)["state"], "waiting")
        proof = dict(id=uid, number=1, installID=build, browse=page, identifier=self.element["identifier"], site=site)
        common.save(self.out / f"{uid}.1.match.json", proof)
        self.expect("inbox_sync", "closed")
        self.assertEqual(self.report(uid)["state"], "review")
        self.decision(uid, 1, action="return", comment="再改颜色")
        self.expect("inbox_sync", "pending")
        second = self.expect("inbox_next", "next")
        item, = second["items"]
        exact = dict(self.exact, line=4, column=column)
        self.assertEqual((item["revision"], item["sourceLocations"]), (2, [exact]))
        self.assertEqual(item["elements"], [self.element])
        shown, = self.expect("inbox_show", "shown", id=uid)["items"]
        self.assertEqual(shown["sourceLocations"], [exact])
        queue = workflow.Queue(self.device)
        self.assertEqual(queue.rows[uid]["ticket"]["installID"], self.build)
        self.assertEqual(queue.rows[uid]["ticket"]["elements"], [self.element])
        self.assertEqual(queue.rows[uid]["matched"], proof)
        batches = queue.mcp["batches"]
        self.assertEqual(batches[first]["sourceLocations"][uid], [self.exact])
        self.assertEqual(batches[second["send_id"]]["sourceLocations"][uid], [exact])

    def test_recapture_proves_only_the_first_element_and_current_source(self):
        # 首元素采用新包位置，另一个元素仍从原包的独立文件取得准确位置，不能串用两个索引。
        uid = self.write_ticket(elements=[self.element, dict(self.element, identifier="help", site="0" * 16)])
        self.expect("inbox_sync", "pending")
        queue = workflow.Queue(self.device)
        row = queue.rows[uid]
        build = common.identifier()
        row["report"]["rounds"] = [dict(number=1, installID=build, result="fixed")]
        row["matched"] = dict(id=uid, number=1, installID=build, identifier="journey.route", site="f" * 16)
        help_source = self.project / "Help.swift"
        help_source.write_text('view.accessibilityIdentifier = "help"\n')
        help_record = dict(file="Help.swift", line=1, column=6,
                           sha256=hashlib.sha256(help_source.read_bytes()).hexdigest())
        common.save(self.index, {"0" * 16: help_record})
        common.save(self.index.with_name(build + ".json"), {"f" * 16: self.record})
        before = copy.deepcopy(row)
        other = dict(self.exact, elementIndex=1, file="Help.swift", line=1, column=6)
        self.assertEqual(sends.source_locations(queue, [row]), {uid: [self.exact, other]})
        # 复拍后源码再次移动，已核对的匹配证明不能替代当前文件内容校验。
        self.source.write_text("\n" + self.original)
        candidate = dict(self.exact, kind="candidate", match="identifier", line=3)
        self.assertEqual(sends.source_locations(queue, [row]), {uid: [candidate, other]})
        self.assertEqual(row, before)

    def test_wrong_proof_or_another_round_cannot_replace_the_baseline(self):
        uid = self.write_ticket(elements=[self.element], browse="trip.day.2")
        self.expect("inbox_sync", "pending")
        queue = workflow.Queue(self.device)
        row = queue.rows[uid]
        build = common.identifier()
        last = dict(number=1, installID=build, result="fixed")
        row["report"]["rounds"] = [last]
        proof = dict(id=uid, number=1, installID=build, browse="trip.day.2", identifier="journey.route", site="f" * 16)
        common.save(self.index.with_name(build + ".json"), {proof["site"]: self.record})
        fallback = {uid: [dict(self.exact, kind="candidate", match="identifier")]}
        for mismatch in (dict(id=common.identifier()), dict(number=2), dict(number=True), dict(installID=self.build),
                         dict(identifier="wrong"), dict(browse=None), dict(browse="trip.day.1"), dict(site=[]),
                         dict(site="e" * 16)):
            with self.subTest(changes=mismatch):
                row["matched"] = dict(proof, **mismatch)
                self.assertEqual(sends.source_locations(queue, [row]), fallback)
        row["matched"] = proof
        row["report"]["rounds"].append(dict(last, number=2, installID=common.identifier()))
        self.assertEqual(sends.source_locations(queue, [row]), fallback)

    def test_malformed_index_never_returns_exact_or_unapproved_file(self):
        fallback = [dict(self.exact, match="identifier", kind="candidate")]
        for changes in (dict(file="../App.swift"), dict(file=str(self.source)), dict(file="Missing.swift"),
                        dict(file=[]), dict(line=True), dict(line=1), dict(line=99), dict(column=-1),
                        dict(column=self.line.index("accessibilityIdentifier")+1), dict(sha256="wrong")):
            with self.subTest(changes=changes):
                common.save(self.index, {self.site: dict(self.record, **changes)})
                self.assertEqual(self.locations(self.element), fallback)
        self.index.write_text("{")
        self.assertEqual(self.locations(self.element), fallback)
        self.index.unlink()
        outside = self.root / "some-index.json"
        common.save(outside, {self.site: self.record})
        self.index.symlink_to(outside)
        self.assertEqual(self.locations(self.element), fallback)

    def test_exact_requires_matching_installation_and_current_hash(self):
        other = self.index.with_name(common.identifier() + ".json")
        common.save(other, {self.site: self.record})
        fallback = [dict(self.exact, match="identifier", kind="candidate")]
        self.assertEqual(self.locations(self.element), fallback)
        common.save(self.index, {self.site: self.record})
        self.assertEqual(self.locations(self.element), [self.exact])
        # 即使行列、文案未动，只改一个换行符也不能继续声称是安装版本的精确位置。
        self.source.write_text(self.original.replace("\r\n", "\n"))
        self.assertEqual(self.locations(self.element), fallback)

    def test_same_build_another_control_cannot_supply_the_initial_or_next_site(self):
        # 两行的文件、摘要、行列和 site 都有效。只交换 site，不能让「周边」指向「收藏」。
        text = (r'v.accessibilityIdentifier("guide.nearby.\(place.id)")' + "\n"
                r'v.accessibilityIdentifier("guide.favorite.\(place.id)")' + "\n")
        self.source.write_text(text)
        base = dict(self.record, column=3, line=1, sha256=hashlib.sha256(text.encode()).hexdigest())
        other = "b" * 16
        entries = {self.site: dict(base, parts=["guide.nearby.", ""]),
                   other: dict(base, line=2, parts=["guide.favorite.", ""])}
        common.save(self.index, dict(version=2, sites=entries))
        element = dict(self.element, identifier="guide.nearby.longjing")
        exact = dict(self.exact, line=1, column=3)
        self.assertEqual(self.locations(element), [exact])
        self.assertEqual(self.locations(dict(element, site=other)),
                         [dict(exact, kind="candidate", match="identifierTemplate")])
        uid = self.write_ticket(elements=[element])
        last = dict(number=1, installID=self.build)
        ticket = common.read(self.out / (uid + ".json"))
        path = self.device.local / f"{uid}.1.match.json"
        proof = dict(last, id=uid, identifier=element["identifier"], site=other)
        row = dict(ticket=ticket)
        common.save(path, proof)
        self.assertFalse(workflow.confirm_frame(self.device, row, last))
        self.assertNotIn("matched", row)
        common.save(path, dict(proof, site=self.site))
        self.assertTrue(workflow.confirm_frame(self.device, row, last))

    def test_versioned_index_requires_a_verifiable_id(self):
        def verify(parts, identifier="journey.route", version=2):
            index = dict(version=version, sites={self.site: dict(self.record, parts=parts)})
            return source_locations.verified_site(index, self.site, identifier)

        self.assertIsNotNone(verify(["journey.route"]))
        self.assertIsNotNone(verify(["journey.", ".tip"], "journey.route.tip"))
        for shape in (None, [], ["journey."], [""], ["", ".route"], ["journey.", ".route"],
                      ["journey.", 1], ["journey.", ".", "route"], "journey.route"):
            self.assertIsNone(verify(shape))
        for version in (True, None, 2.0, 3):
            self.assertIsNone(verify(["journey.route"], version=version))

    def test_swiftui_and_uikit_identifier_label_and_dynamic_template(self):
        self.source.write_text(
            'button.accessibilityIdentifier = "journey.route"\n'
            'button.setTitle("今日行程", for: .normal)\n'
            'Text("另一个标题")\n'
            '.accessibilityIdentifier("journey.day.\\(day.id)")\n'
            'label.text = "小标题"\n'
            'Button("继续") { next() }\n')
        elements = [self.element, dict(self.element, identifier="journey.day.3"),
                    *(dict(self.element, identifier="", label=text) for text in ("今日行程", "另一个标题", "小标题", "继续"))]
        results = self.locations(*elements)
        self.assertEqual([(r["elementIndex"], r["line"], r["match"]) for r in results],
                         [(0, 1, "identifier"), (1, 4, "identifierTemplate"), (2, 2, "label"),
                          (3, 3, "label"), (4, 5, "label"), (5, 6, "label")])
        self.assertTrue(all(r["kind"] == "candidate" for r in results))

    def test_duplicate_hits_are_ambiguous_not_automatic_choices(self):
        for name in ("Other.swift", "A.swift", "B.swift", "C.swift"):
            (self.project / name).write_text(self.original)
        results = self.locations(self.element)
        self.assertEqual([r["file"] for r in results], ["A.swift", "App.swift", "B.swift"])
        self.assertTrue(all(r["kind"] == "ambiguous" and r["match"] == "identifier" for r in results))

    def test_no_hits_for_comments_unrelated_strings_or_user_supplied_patterns(self):
        self.source.write_text(
            '// .accessibilityIdentifier("journey.route")\n'
            '/* outer /* inner */ Text("今日行程") */\n'
            'let demo = #"Button("今日行程")"#\n'
            'let literal = """\nText("今日行程")\n"""\n'
            'let name = "今日行程"\n'
            'let title = "今日行程"\n'
            'let accessibilityIdentifier = "journey.route"\n'
            'label.text = "今日行程" + suffix\n'
            'Text("今日行程".localized)\n'
            'Button("出发") { start() }\n')
        self.assertEqual(self.locations(self.element, dict(self.element, identifier="", label=".*"),
                                        dict(self.element, identifier="../App.swift", label="")), [])

    def test_changed_source_scope_excludes_siblings_symlinks_and_dependencies(self):
        folder = self.project / "业务"
        folder.mkdir()
        (folder / "Else.swift").write_text("struct Else {}")
        (folder / "Linked.swift").symlink_to(self.source)
        (folder / "Package").mkdir()
        (folder / "Package" / "Package.swift").touch()
        (folder / "Package" / "App.swift").write_text(self.original)
        # 即使索引写了同名相对路径，只有当前授权快照中存在的源文件才有资格参与定位。
        config = dict(self.config, sourceRoot=str(folder))
        sources = agent.sources(common.edit_root(config))
        self.assertEqual(set(sources), {Path("Else.swift")})
        common.save(self.index, {self.site: self.record})
        ticket = dict(id="ticket", installID=self.build, elements=[self.element])
        self.assertEqual(source_locations.locate(self.device.root, [ticket], sources), {"ticket": []})


if __name__ == "__main__":
    unittest.main()
