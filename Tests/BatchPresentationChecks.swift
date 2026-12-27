import Foundation

/// 单独链接共用的显示模型和 Mac 注释类型。所有输入都在内存构造，避免访问真实手机队列。
@main
struct BatchPresentationChecks {
    static func main() throws {
        try verifyDiscovery()
        try verifySigning()
        // 初次未加载时列表可能为空。异步到达的第一份真实草稿集沿用原有默认勾选。
        var selection = LLDraftSelection()
        selection.refresh([])
        selection.refresh(["a", "b"])
        precondition(selection.selected == ["a", "b"])
        selection.toggle("a")
        selection.refresh(["a", "b", "c"])
        precondition(selection.selected == ["b"])
        selection.refresh(["a", "c"])
        precondition(selection.selected.isEmpty)

        // 超过上限的收件箱不能预选任意子集。到达上限后仍可取消再改选。
        var large = LLDraftSelection()
        let ids = (0...8).map { String($0) }
        large.refresh(ids)
        precondition(large.selected.isEmpty)
        for id in ids { large.toggle(id) }
        precondition(large.selected.count == 8 && !large.selected.contains("8"))
        large.toggle("0")
        large.toggle("8")
        precondition(large.selected.contains("8") && !large.selected.contains("0"))

        let send = UUID().uuidString
        let next = UUID().uuidString
        let build = UUID().uuidString
        let prior = LLRound(number: 1, request: "改标题", reply: "已改", installID: build, result: "fixed", sendID: send)
        let location = LLSourceLocation(file: "Detail.swift", line: 42, column: 12, elementIndex: 0,
                                        kind: "exact", match: "site")
        let neighbor = LLSourceLocation(file: "Card.swift", line: 20, column: 1, elementIndex: 1,
                                        kind: "ambiguous", match: "label")
        var first = LLTicket(id: "a", note: "改标题", kind: "fix", created: 1, sent: true,
                             installID: build, screen: "Guide", context: "", rect: [0, 0, 1, 1])
        let second = LLTicket(id: "b", note: "改字号", kind: "fix", created: 2, sent: true,
                              installID: build, screen: "Guide", context: "", rect: [0, 0, 1, 1],
                              browse: "v1.detail")
        // 老版票据没有诊断字段。新版本应能在缺失、完整和无键盘三种情况下保留证据。
        let oldTicket = try JSONDecoder().decode(LLTicket.self, from: JSONEncoder().encode(first))
        precondition(oldTicket.observations == nil)
        var inspected = first
        inspected.observations = LLObservations(trail: [.init(kind: "tap", secondsAgo: 60)],
                                                logs: [.init(kind: "detail_open", secondsAgo: 30)],
                                                keyboard: [0, 510, 390, 334],
                                                hierarchy: ["UIWindow", "UILabel"])
        let loaded = try JSONDecoder().decode(LLTicket.self, from: JSONEncoder().encode(inspected))
        precondition(loaded.observations?.logs.first?.kind == "detail_open")
        precondition(loaded.observations?.summary.contains("UIWindow › UILabel") == true)
        precondition(loaded.observations?.keyboard == [0, 510, 390, 334])
        let blank = LLObservations(trail: [], logs: [], keyboard: nil, hierarchy: [])
        let minimal = try JSONDecoder().decode(LLObservations.self, from: JSONEncoder().encode(blank))
        precondition(minimal.keyboard == nil && minimal.summary.contains("未遮挡"))
        first.elements = [LLElement(identifier: "ll6.Text.token", label: "", role: "SwiftUI", rect: [], site: nil)]
        precondition(first.page == "Guide" && first.targetName == "SwiftUI Text")
        first.viewport = LLViewport(tab: "Home", scroll: "List", offset: 75)
        precondition(first.page.contains("Home") && first.page.contains("75 pt"))
        first.browse = "v1.home"
        precondition(first.page == "v1.home")

        // 同一安装先后复拍两个页面，已进入 review 的页面可以单独验收，另一页仍须等待。
        let review = LLReport(id: "a", state: "review", message: "", rounds: [prior],
                              sendID: send, sourceLocations: [neighbor, location])
        let waiting = LLReport(id: "b", state: "waiting", message: "", rounds: [prior], sendID: send)
        let batch = LLBatchProgress(id: send, entries: [(first, review), (second, waiting)])
        precondition(batch.ready == 1 && batch.waiting == 1 && batch.accepted == 0 && batch.total == 2)
        precondition(batch.title.contains("2 页") && waiting.capturedRounds.isEmpty)
        precondition(review.primaryLocations == [location] && review.capturedRounds.count == 1)
        let row = Annotation(ticket: first, report: review, folder: "/test", pending: nil)
        precondition(row.matches("DETAIL.swift:42") && row.matches("v1.home") && row.matches(send))
        precondition(!row.matches("Card.swift") && row.canReview)

        // 旧发送号在补充需求待领取期间不能泄露旧轮次的位置。已完成的另一项独立留档。
        let returned = LLReport(id: "a", state: "sent", message: "", rounds: [prior],
                                sendID: send, sourceLocations: [location])
        precondition(returned.currentSend == nil && returned.primaryLocations.isEmpty && returned.displayNumber == 2)
        let working = LLReport(id: "a", state: "working", message: "", rounds: [prior], sendID: next)
        // 待领取可直接删，处理中必须带原执行号停止。停止未确认前禁止删除和重发。
        let sentEntry = LLTrashRequest.Entry(first, returned, state: "sent")
        precondition(sentEntry.editable && sentEntry.allows(.withdraw) && !sentEntry.allows(.stop))
        let run = LLTrashRequest.Entry(first, working, state: "working")
        precondition(!run.editable && run.allows(.stop) && run.runID == next)
        let stop = LLTrashRequest(restore: false, entries: [run], action: .stop)
        let wire = try JSONDecoder().decode(LLTrashRequest.self, from: JSONEncoder().encode(stop))
        precondition(wire.entries == [run] && wire.action == .stop)
        precondition(TicketStage.stopping.inProgress && TicketStage.stopping.group == .sent)
        for stage in [TicketStage.withdrawn, .stopped] {
            let entry = LLTrashRequest.Entry(first, nil, state: stage.rawValue)
            precondition(entry.editable && entry.allows(.resend) && stage.group == .inactive)
        }
        let oldDelete = Data(#"{"id":"old","restore":false,"entries":[{"id":"a","source":"b","round":0,"state":"draft","version":0}]}"#.utf8)
        let legacyDelete = try JSONDecoder().decode(LLTrashRequest.self, from: oldDelete)
        precondition(legacyDelete.action == nil && legacyDelete.entries.first?.runID == nil)
        let accepted = LLReport(id: "b", state: "accepted", message: "", rounds: [prior])
        let old = LLBatchProgress(id: send, entries: [(first, working), (second, accepted)])
        precondition(old.total == 2 && old.accepted == 1 && old.moved == 1)
        precondition(LLBatchProgress(id: next, entries: [(first, working), (second, accepted)]).total == 1)

        let legacy = Data(#"{"id":"old","state":"sent","message":"","rounds":[]}"#.utf8)
        let decoded = try JSONDecoder().decode(LLReport.self, from: legacy)
        precondition(decoded.currentSend == nil && decoded.primaryLocations.isEmpty)
        let restored = try JSONDecoder().decode(LLReport.self, from: JSONEncoder().encode(review))
        precondition(restored.currentSend == send && restored.primaryLocations == [location])
        try verifyCatalog()
        try verifyCommandPath()
        print("工作台验证通过，覆盖工程识别、签名团队选择、草稿选择、八条限制、逐页复拍、逐项验收、退回重领、位置检索、跨设备目录、监听权限和命令搜索路径。")
    }

    /// 只输入工程与设备时不传任何手动选项。选择过程只允许在一个未决字段停下。
    static func verifyDiscovery() throws {
        let request = DiscoveryRequest(project: "/test", device: "phone", platform: "device",
                                       scheme: "", target: "", sourceRoot: "", revision: 0)
        precondition(request.arguments == ["discover", "--project", "/test", "--device", "phone", "--platform", "device"])
        let path = "/test/Sample.xcworkspace"
        var row: [String: Any] = ["containers": [path], "container": path, "schemes": ["Run", "Beta"],
                                  "scheme": "", "target": "", "targets": [], "sourceRoot": "", "sourceRoots": [],
                                  "bundle": "", "history": false, "notice": ""]
        func decode() throws -> ProjectDiscovery {
            try ProjectDiscovery.decode(JSONSerialization.data(withJSONObject: row), for: request)
        }
        let partial = try decode()
        precondition(!partial.complete)
        row["scheme"] = "Run"
        row["target"] = "Client"
        row["targets"] = ["Client"]
        row["bundle"] = "test.client"
        row["sourceRoot"] = "/test/Sources"
        precondition((try? decode()) == nil)
        var team: [String: Any] = ["target": "Other", "bundle": "test.client", "team": "TARGET0001",
                                   "source": "target", "candidates": []]
        row["signing"] = team
        precondition((try? decode()) == nil)
        team["target"] = "Client"
        row["signing"] = team
        let preview = try decode()
        precondition(preview.complete && preview.sourceRoot == "/test/Sources")
    }

    /// 无需访问本机证书。验证实际工作台使用的自动选择、手填覆盖、候选确认及保存参数。
    static func verifySigning() throws {
        let automatic = SigningInfo(target: "Voyage", bundle: "test.voyage", team: "TARGET0001",
                                    source: .target, candidates: [])
        precondition(automatic.selected(pick: "STALE00000", manual: "") == automatic.team)
        precondition(automatic.selected(pick: "", manual: "bad") == nil)
        precondition(automatic.selected(pick: "", manual: " other00001 ") == "OTHER00001")
        let args = try automatic.arguments(for: automatic.team)
        precondition(args.count == 2 && args[0] == "--expected-signing")
        let expected = try JSONDecoder().decode([String].self, from: Data(args[1].utf8))
        precondition(expected == [automatic.target, automatic.bundle, automatic.team])
        let pick = SigningInfo(target: "Voyage", bundle: "test.voyage", team: "",
                               source: .choose, candidates: ["CHOICE0001"])
        precondition(pick.selected(pick: "", manual: "") == nil)
        precondition(pick.selected(pick: "TARGET0001", manual: "") == nil)
        precondition(pick.selected(pick: "CHOICE0001", manual: "") == "CHOICE0001")
        let selected = try pick.arguments(for: "CHOICE0001")
        precondition(selected.suffix(2) == ["--team", "CHOICE0001"])
    }

    /// 两个同名工程的任务刻意使用同一 UUID。列表只允许跳入当前设备，另一台仅展示摘要。
    static func verifyCatalog() throws {
        let id = UUID().uuidString
        let batch = UUID().uuidString
        let first: [String: Any] = ["id": id, "note": "调深标题", "page": "散步笔记",
                                    "sendID": batch, "round": 2, "state": "review", "created": 1]
        let second: [String: Any] = ["id": id, "note": "增大按钮", "state": "accepted", "created": 2]
        var phone: [String: Any] = ["id": "p", "name": "行旅", "projectPath": "/test", "scheme": "Walk",
                                    "bundle": "dev.test", "platform": "device", "device": "phone",
                                    "target": "Main", "sourceRoot": "/test/App", "selected": true,
                                    "synced": 8, "items": [first]]
        var simulator = phone
        simulator.merge(["id": "s", "platform": "sim", "device": "sim", "selected": false, "items": [second]]) {
            _, replacement in replacement
        }
        var status: [String: Any] = ["supported": true, "enabled": false, "running": false,
                                     "ready": false, "terminal": false, "scopeID": "p", "message": ""]
        func load() throws -> ProjectCatalog {
            let raw: [String: Any] = ["apps": [phone, simulator], "background": status, "addedID": "s"]
            return try ProjectCatalog.decode(JSONSerialization.data(withJSONObject: raw))
        }
        let catalog = try load()
        var snapshot = WorkspaceSnapshot(project: "/test", target: "Main", sourceRoot: "/test/App",
                                         scheme: "Walk", bundle: "dev.test", device: "phone", platform: "device")
        snapshot.mcp = CodexBinding(bound: true, session: UUID().uuidString, active: false, sendID: "", step: "",
                                    autoWake: true, native: true, nativeReady: false, nativeMessage: nil, nativeCanResume: false)
        precondition(catalog.matches(snapshot) && catalog.addedID == "s")
        let all = catalog.rows(project: nil, device: nil, group: nil, search: " 行旅 ")
        precondition(all.map(\.id) == ["s/" + id, "p/" + id])
        precondition(catalog.rows(project: "s", device: nil, group: .review, search: "").isEmpty)
        precondition(catalog.rows(project: nil, device: "sim/sim", group: .closed, search: "按钮").count == 1)
        precondition(catalog.rows(project: nil, device: "device/phone", group: .review, search: "笔记").count == 1)
        precondition(catalog.rows(project: nil, device: nil, group: nil, search: batch.lowercased()).count == 1)
        let current = catalog.apps[0]
        let other = catalog.apps[1]
        precondition(catalog.allows(.select, app: other, snapshot: snapshot))
        precondition(!catalog.allows(.remove, app: current, snapshot: snapshot))
        precondition(catalog.allows(.remove, app: other, snapshot: snapshot))
        precondition(catalog.allows(.start, app: current, snapshot: snapshot))
        precondition(!catalog.allows(.start, app: other, snapshot: snapshot))
        // 只有从未投递的原生任务可以在此恢复。切换和接管仍然禁止。
        let idle = snapshot.mcp
        for resumable in [false, true] {
            snapshot.mcp = CodexBinding(bound: true, session: UUID().uuidString, active: true, sendID: batch,
                                        step: "", autoWake: true, native: true, nativeReady: false,
                                        nativeMessage: nil, nativeCanResume: resumable)
            precondition(catalog.allows(.start, app: current, snapshot: snapshot) == resumable)
            precondition(!catalog.allows(.select, app: other, snapshot: snapshot))
        }
        snapshot.mcp = idle
        snapshot.sourceRoot = "/test/Other"
        precondition(!catalog.allows(.start, app: current, snapshot: snapshot))
        snapshot.sourceRoot = "/test/App"
        status["terminal"] = true
        let terminal = try load()
        precondition(!terminal.allows(.start, app: current, snapshot: snapshot))
        precondition(!terminal.allows(.select, app: other, snapshot: snapshot))
        status["terminal"] = false
        status["enabled"] = true
        status["running"] = true
        let managed = try load()
        precondition(!managed.allows(.start, app: current, snapshot: snapshot))
        precondition(!managed.allows(.select, app: other, snapshot: snapshot))
        snapshot.mcp = nil
        precondition(managed.allows(.stop, app: current, snapshot: snapshot))
        var pending = first
        pending["state"] = "waiting"
        phone["items"] = [pending]
        let capturing = try load()
        precondition(!capturing.allows(.stop, app: current, snapshot: snapshot))
        status["enabled"] = false
        status["running"] = false
        let waiting = try load()
        precondition(!waiting.allows(.select, app: other, snapshot: snapshot))
        phone["items"] = [first, first]
        precondition((try? load()) == nil)
        phone["items"] = [first]
        simulator["selected"] = true
        precondition((try? load()) == nil)
        precondition(LoopClient.returnsCatalog(["project-add"]) && LoopClient.returnsCatalog(["background", "stop"]))
        precondition(!LoopClient.returnsCatalog(["install"]))
    }

    /// Finder 的默认 PATH 不含 npm 全局安装目录。用独立目录模拟不同版本的 nvm，
    /// 不执行其中的文件，已有系统 Node 时也不改变默认顺序。
    static func verifyCommandPath() throws {
        let files = FileManager.default
        let home = files.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? files.removeItem(at: home) }
        for version in ["v9.0.0", "v20.0.1", "invalid"] {
            let bin = home.appendingPathComponent(".nvm/versions/node/" + version + "/bin")
            try files.createDirectory(at: bin, withIntermediateDirectories: true)
            for program in ["node", "codex"] {
                precondition(files.createFile(atPath: bin.appendingPathComponent(program).path, contents: Data(),
                                              attributes: [.posixPermissions: 0o700]))
            }
        }
        let original = "/usr/bin:/bin:/usr/sbin:/sbin"
        let basic = LoopClient.commandPath(original: original, home: home.path, needsNode: false)
        precondition(basic.hasPrefix(original + ":" + home.path + "/.npm-global/bin:"))
        precondition(!basic.contains(".nvm/"))
        let resolved = LoopClient.commandPath(original: original, home: home.path, needsNode: true)
        let systemContainsBoth = ["node", "codex"].allSatisfy { name in
            basic.split(separator: ":").contains { files.isExecutableFile(atPath: String($0) + "/" + name) }
        }
        // macOS 枚举目录时会将临时目录的 /var 展开为 /private/var。用本次测试独有的
        // 目录名与版本后缀核对选择结果，保留 Finder 的原始 PATH 前缀。
        if systemContainsBoth {
            precondition(resolved == basic)
        } else {
            precondition(resolved.hasPrefix(basic + ":"))
            precondition(resolved.hasSuffix("/" + home.lastPathComponent + "/.nvm/versions/node/v20.0.1/bin"))
            precondition(resolved.split(separator: ":").count == basic.split(separator: ":").count + 1)
        }
    }
}
