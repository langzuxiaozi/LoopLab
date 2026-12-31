#if DEBUG
import UIKit

/// 用不可变快照给收件箱渲染，不让一轮旧的点击操作越过更新后的报告。
struct LoopRecord {
    let ticket: LLTicket
    let report: LLReport?
    let decision: LLDecision?
    var captureProblem: String?
    var trashPending = false
    var deleted: Bool { report?.deletedAt != nil }
    var entry: LLTrashRequest.Entry {
        LLTrashRequest.Entry(ticket, report, state: deleted ? report?.state ?? "" : state)
    }
    var round: LLRound? { report?.rounds.last }
    /// 处理中收到的是步骤消息。上一轮的答复只在历史里展示，避免把它当成本轮结论。
    var progress: String? {
        if state == "waiting", let captureProblem { return captureProblem }
        guard ["sent", "working", "stopping", "stopped", "withdrawn", "building", "waiting", "unverified", "failed"].contains(state),
              let report, report.state != "draft", !report.message.isEmpty else { return nil }
        return report.message
    }
    var pendingNote: String? {
        if let note = report?.pending, !note.isEmpty { return note }
        return decision?.action == "return" ? decision?.comment : nil
    }
    // 本地的 accepting、abandoning 等过渡状态不接受下一次确认。这里必须读取显示状态，
    // 下方 state 计算中则只看原报告，否则会递归读取自身。
    var canReview: Bool { LLTicketStage(rawValue: state)?.canReview == true }
    var state: String {
        if trashPending { return "recycling" }
        if deleted { return "deleted" }
        if decision?.action == "abandon", report?.state == "waiting" { return "abandoning" }
        if let decision, let report, LLTicketStage(rawValue: report.state)?.canReview == true {
            return decision.action == "accept" ? "accepting" : "returning"
        }
        guard let report, report.state != "draft" else { return ticket.sent ? "sent" : "draft" }
        return report.state
    }
    var status: String {
        switch state {
        case "recycling": return "等待 Mac 确认"
        case "deleted": return "最近删除"
        case "draft": return "未发送"
        case "sent": return "已发送 · 等待认领"
        case "working": return "Codex 正在处理"
        case "withdrawn": return "已撤销发送"
        case "stopping": return "正在停止 · 等待确认"
        case "stopped": return "已停止"
        case "building": return "正在构建和安装"
        case "waiting": return "等待匹配页面"
        case "abandoning": return "已请求结束复拍 · 等待同步"
        case "unverified": return "已结束 · 未验证"
        case "review": return "等待验收"
        case "answered": return "已回复"
        case "accepted": return "已接受"
        case "accepting": return "已接受 · 等待同步"
        case "returning": return "已退回 · 等待同步"
        case "failed": return "需要处理"
        default: return "同步中"
        }
    }
}

/// 手机只更新 out/，Mac 只更新 in/。所有手机读写通过同一 actor 串行化，
/// 不在 UI 线程执行 PNG 编码或文件 I/O，也不依赖文件枚举的顺序。
actor LoopStore {
    static let shared = LoopStore()
    private var root: URL?
    // 只保留本机正在等待的诊断。不把页面特征发回 Mac，也不为每一帧写文件。
    private var captureIssues = [String: (round: Int, message: String)]()
    #if LOOPLAB_TARGET_SCOPE
    private var transfer = LoopTransfer()
    #endif
    /// 一次点击发送对应一份清单。原始票据和截图都已存在，无需逐条覆写 sent。
    /// 只有完整清单能让 Mac 同时领取所有成员，文件名和内容使用同一个 UUID。
    private struct Submission: Codable {
        let id: String
        let ids: [String]
    }

    private func submissions(_ dir: URL, files: [URL]? = nil) throws -> Set<String> {
        // 收件箱每次只枚举一次目录、解析一次清单，避免为每条标注重复扫描全部历史。
        let entries = try files ?? FileManager.default.contentsOfDirectory(
            at: dir.appendingPathComponent("out"), includingPropertiesForKeys: nil, options: .skipsHiddenFiles)
        var ids: Set<String> = []
        for file in entries where file.lastPathComponent.hasSuffix(".send.json") {
            guard let group = read(Submission.self, file), UUID(uuidString: group.id) != nil,
                  file.lastPathComponent == group.id + ".send.json", (1...LLDraftSelection.limit).contains(group.ids.count),
                  group.ids.allSatisfy({ UUID(uuidString: $0) != nil }),
                  Set(group.ids).count == group.ids.count else { continue }
            ids.formUnion(group.ids)
        }
        return ids
    }
    enum Failure: LocalizedError {
        case storage, changed, crop
        case mismatch(String)
        var errorDescription: String? {
            switch self {
            case .storage: return "收件箱暂不可用，请检查剩余空间。"
            case .changed: return "状态已更新，请重新打开这条标注。"
            case .crop: return "无法保存画面，请重新选择区域。"
            case .mismatch(let message): return message
            }
        }
    }

    @discardableResult
    func prepare() throws -> URL {
        if let root {
            #if LOOPLAB_TARGET_SCOPE
            // 票据本身已提交，短暂 I/O 故障只重试发布清单，不能重新创建用户决定。
            if transfer.pending { try transfer.publish(root) }
            #endif
            return root
        }
        let fm = FileManager.default
        let support = try fm.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
        var dir = support.appendingPathComponent("LoopLab/v1", isDirectory: true)
        for name in ["in", "out"] {
            try fm.createDirectory(at: dir.appendingPathComponent(name), withIntermediateDirectories: true)
        }
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try dir.setResourceValues(values)
        try Data(LoopBuild.id.utf8).write(to: dir.appendingPathComponent("out/ready.txt"), options: .atomic)
        #if LOOPLAB_TARGET_SCOPE
        try transfer.publish(dir)
        #endif
        root = dir
        return dir
    }

    private func read<T: Decodable>(_ type: T.Type, _ url: URL) -> T? {
        guard let meta = try? url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey]),
              meta.isRegularFile == true, meta.isSymbolicLink != true, let size = meta.fileSize, size <= 2_000_000,
              let bytes = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(type, from: bytes)
    }

    private func record(_ id: String, dir: URL, submitted: Set<String> = []) -> LoopRecord? {
        // 覆盖安装保留同包目录。读取报告或参与批量发送前先核对原始票据的安装来源，
        // 只允许当前工程、当前设备已确认的历史和本次构建。切回原工程仍可读取旧文件。
        guard UUID(uuidString: id) != nil,
              var ticket = read(LLTicket.self, dir.appendingPathComponent("out/\(id).json")),
              ticket.id == id, LoopBuild.trustedInstalls.contains(ticket.installID) else { return nil }
        // 兼容旧版原地提交的票据。即使 Mac 尚未收到新清单，手机也不能再次发送同一草稿。
        ticket.sent = ticket.sent || submitted.contains(id)
        let incoming = read(LLReport.self, dir.appendingPathComponent("in/\(id).json"))
        let report = incoming?.id == id ? incoming : nil
        let decision = report?.rounds.last.flatMap { round -> LLDecision? in
            guard let d = read(LLDecision.self, dir.appendingPathComponent("out/\(id).\(round.number).decision.json")),
                  d.id == id, d.number == round.number else { return nil }
            // Mac 可能已经收到复拍图并进入 review。忽略迟到的放弃意图，
            // 以免误显示成“退回”，还要允许用户对真正的新图作出决定。
            if d.action == "abandon" {
                return report?.state == "waiting" && d.installID == round.installID ? d : nil
            }
            return ["return", "accept"].contains(d.action) ? d : nil
        }
        var item = LoopRecord(ticket: ticket, report: report, decision: decision)
        if let issue = captureIssues[id] {
            if item.state == "waiting", item.round?.number == issue.round, item.round?.installID == LoopBuild.id {
                item.captureProblem = issue.message
            } else {
                captureIssues.removeValue(forKey: id)
            }
        }
        return item
    }

    func all() throws -> [LoopRecord] {
        let dir = try prepare()
        let files = try FileManager.default.contentsOfDirectory(at: dir.appendingPathComponent("out"),
                                                                includingPropertiesForKeys: nil, options: .skipsHiddenFiles)
        let submitted = try submissions(dir, files: files)
        try consumeDiscard(in: dir, submitted: submitted)
        // 只在收到匹配原安装的过期凭证后删除附件。先删附件再删票据，中断后可继续。
        var items = files.filter { $0.pathExtension == "json" }
            .compactMap { record($0.deletingPathExtension().lastPathComponent, dir: dir, submitted: submitted) }
        let expired = Set(items.filter {
            $0.report?.state == "purged" && $0.report?.purgeSource == $0.ticket.installID
        }.map(\.ticket.id))
        var changed = false
        if !expired.isEmpty {
            let fm = FileManager.default
            for url in files {
                let parts = url.lastPathComponent.split(separator: ".", maxSplits: 1)
                guard parts.count == 2, expired.contains(String(parts[0])),
                      parts[1].range(of: #"^((base\.|crop\.)?png|[0-9]+\.(after\.png|(decision|match)\.json))$"#,
                                     options: .regularExpression) != nil else { continue }
                try fm.removeItem(at: url)
            }
            for id in expired { try fm.removeItem(at: dir.appendingPathComponent("out/\(id).json")) }
            items.removeAll { expired.contains($0.ticket.id) }
            changed = true
        }
        // 未确认的请求不可再次发送。回执版本前进后清掉已消费的请求，不依赖设备时钟。
        let versions = Dictionary(uniqueKeysWithValues: items.map { ($0.ticket.id, $0.entry.version) })
        var pending = Set<String>()
        for file in files where file.lastPathComponent.hasSuffix(".trash.json") {
            guard let req = read(LLTrashRequest.self, file), file.lastPathComponent == req.id + ".trash.json",
                  req.entries.allSatisfy({ LoopBuild.trustedInstalls.contains($0.source) }) else { continue }
            if req.entries.allSatisfy({ entry in
                expired.contains(entry.id) || (versions[entry.id] ?? -1) > entry.version
            }) {
                try FileManager.default.removeItem(at: file)
                changed = true
            } else {
                pending.formUnion(req.entries.filter { versions[$0.id] == $0.version }.map(\.id))
            }
        }
        #if LOOPLAB_TARGET_SCOPE
        if changed { try transfer.publish(dir) }
        #else
        _ = changed
        #endif
        for i in items.indices { items[i].trashPending = pending.contains(items[i].ticket.id) }
        return items
            .sorted { $0.ticket.created > $1.ticket.created }
    }

    /// Mac 只有经设备配对的应用容器写入通道，不能直接删除手机文件。只消费当前安装的
    /// 一次性草稿清理请求。原票据来源、当前状态和批量发送清单要同时一致，绝不删除历史。
    private func consumeDiscard(in dir: URL, submitted: Set<String>) throws {
        struct Request: Decodable { let id: String; let source: String; let build: String }
        let file = dir.appendingPathComponent("in/discard-draft.json")
        let fm = FileManager.default
        guard fm.fileExists(atPath: file.path), let request = read(Request.self, file),
              request.build == LoopBuild.id, UUID(uuidString: request.id)?.uuidString == request.id,
              !submitted.contains(request.id), let item = record(request.id, dir: dir, submitted: submitted),
              item.ticket.installID == request.source, !item.ticket.sent, item.state == "draft",
              item.report?.state == "draft", item.report?.rounds.isEmpty == true, item.decision == nil else { return }
        // 先移除附件，最后移除票据。短暂 I/O 错误后仍能检查归属并重试剩余文件。
        let files = [".crop.png", ".base.png", ".png", ".json"].map {
            dir.appendingPathComponent("out/" + request.id + $0)
        } + [dir.appendingPathComponent("in/" + request.id + ".json"), file]
        for url in files where fm.fileExists(atPath: url.path) {
            try fm.removeItem(at: url)
        }
        #if LOOPLAB_TARGET_SCOPE
        try transfer.publish(dir)
        #endif
    }

    /// 票据已落盘后，即使发送清单写入失败也要保留草稿。界面可引导用户在收件箱重试，
    /// 避免再次点击时重复编码同一张截图、创建第二条标注。
    enum SaveResult { case draft, submitted, sendFailed }

    func save(_ capture: LoopCapture, mark: LoopMark, note: String, kind: String,
              sendNow: Bool = false) throws -> SaveResult {
        let dir = try prepare().appendingPathComponent("out")
        let size = capture.image.size
        let rect = mark.bounds.intersection(CGRect(origin: .zero, size: size))
        guard !rect.isEmpty else { throw Failure.crop }
        let elements = capture.targets(around: rect)
        // 重复实例仍然能提供源码和画面供问答。修复必须能够重新确认目标，
        // 因此在写出任何附件前拒绝有歧义的主元素，保留输入让用户调整选框。
        if kind == "fix", elements?.first?.isAmbiguous == true {
            throw Failure.mismatch(LLElement.ambiguousHint)
        }
        guard let png = capture.attachments(for: mark) else { throw Failure.crop }
        let id = UUID().uuidString
        let original = LLTicket(id: id, note: note, kind: kind, created: Date().timeIntervalSince1970,
                              sent: false, installID: LoopBuild.id, screen: capture.screen,
                              context: capture.context(around: rect),
                              rect: [rect.minX / size.width, rect.minY / size.height,
                                     rect.width / size.width, rect.height / size.height],
                              elements: elements, browse: capture.browse, viewport: capture.viewport)
        #if LOOPLAB_OBSERVATIONS
        // 在存储 actor 上查询冻结时刻之前的事件。日志不可用时继续保存截图和其他证据。
        var ticket = original
        ticket.observations = capture.observation?.report(hierarchy: capture.ranked(around: rect).first?.hierarchy ?? [])
        #else
        let ticket = original
        #endif
        // JSON 作为提交标志最后写入；失败时仅清理本次独立 UUID 的半成品。
        var written: [URL] = []
        do {
            for (suffix, data) in [(".png", png.marked), (".base.png", png.base), (".crop.png", png.crop)] {
                let url = dir.appendingPathComponent(id + suffix)
                try data.write(to: url, options: .atomic)
                written.append(url)
            }
            try JSONEncoder().encode(ticket).write(to: dir.appendingPathComponent("\(id).json"), options: .atomic)
        } catch {
            for file in written { try? FileManager.default.removeItem(at: file) }
            throw error
        }
        // 同一 actor 内无挂起点。直接用本次新建的 UUID 提交，不读取或改变收件箱的批量选择。
        // 截图、票据与可选的发送清单写完后只发布一次传输索引。发布失败由 prepare 重试。
        defer {
            #if LOOPLAB_TARGET_SCOPE
            try? transfer.publish(dir.deletingLastPathComponent())
            #endif
        }
        guard sendNow else { return .draft }
        do {
            try writeSubmission([id], to: dir)
            return .submitted
        } catch {
            return .sendFailed
        }
    }

    /// 单条和批量都以一份原子写入的清单为发送凭证。Mac 按清单领取，不会合并相邻点击。
    private func writeSubmission(_ ids: [String], to out: URL) throws {
        let group = Submission(id: UUID().uuidString, ids: ids)
        let file = out.appendingPathComponent("\(group.id).send.json")
        try JSONEncoder().encode(group).write(to: file, options: .atomic)
    }

    /// 对照用户刚刚看到的完整集合。任一成员过期则整组不发送，避免用户以为一并提交。
    /// 同一批只写一份原子意图。所有成员都必须仍属于打开面板时的状态。
    func recycle(_ request: LLTrashRequest) throws {
        let latest = try all()
        let entries = Set(latest.filter { !$0.trashPending && $0.deleted == request.restore }.map(\.entry))
        guard (1...500).contains(request.entries.count),
              Set(request.entries.map(\.id)).count == request.entries.count,
              !request.restore || request.action == nil,
              request.action != .stop || request.entries.count == 1,
              request.entries.allSatisfy({ $0.allows(request.action) && entries.contains($0) }) else { throw Failure.changed }
        let dir = try prepare()
        try JSONEncoder().encode(request).write(to: dir.appendingPathComponent("out/\(request.id).trash.json"), options: .atomic)
        #if LOOPLAB_TARGET_SCOPE
        try? transfer.publish(dir)
        #endif
    }

    func send(ids: [String]) throws {
        let drafts = try all().filter { $0.state == "draft" }
        if drafts.contains(where: {
            ids.contains($0.ticket.id) && $0.ticket.kind == "fix" && $0.ticket.elements?.first?.isAmbiguous == true
        }) { throw Failure.mismatch(LLElement.ambiguousHint) }
        let available = Set(drafts.map(\.ticket.id))
        guard available.isSuperset(of: ids) else { throw Failure.changed }
        let dir = try prepare()
        let submitted = try submissions(dir)
        guard (1...LLDraftSelection.limit).contains(ids.count), Set(ids).count == ids.count,
              ids.allSatisfy({ record($0, dir: dir, submitted: submitted)?.state == "draft" })
        else { throw Failure.changed }
        try writeSubmission(ids, to: dir.appendingPathComponent("out"))
        #if LOOPLAB_TARGET_SCOPE
        try? transfer.publish(dir)
        #endif
    }

    func decide(_ decision: LLDecision) throws {
        guard try all().contains(where: { $0.ticket.id == decision.id && !$0.trashPending && !$0.deleted })
        else { throw Failure.changed }
        let dir = try prepare()
        // actor 能串行处理手机上的点击，Mac 仍可能在用户阅读时更新报告。
        // 按轮号核对刚才看到的版本，避免把上一轮的「接受」提交给下一轮。
        guard let latest = record(decision.id, dir: dir),
              latest.round?.number == decision.number, latest.decision == nil else { throw Failure.changed }
        if decision.action == "abandon" {
            // 用户只授权结束这一轮。abandoning 在本机立即阻止下一次轮询复拍，
            // 最终状态仍由 Mac 比对轮号、安装号后写回，不能伪造验收成功。
            guard latest.state == "waiting", latest.round?.result == "fixed",
                  decision.installID == LoopBuild.id, latest.round?.installID == LoopBuild.id,
                  decision.comment.isEmpty else { throw Failure.changed }
        } else {
            guard LLTicketStage(rawValue: latest.state)?.canReview == true,
                  ["accept", "return"].contains(decision.action) else { throw Failure.changed }
        }
        let file = dir.appendingPathComponent("out/\(decision.id).\(decision.number).decision.json")
        try JSONEncoder().encode(decision).write(to: file, options: .atomic)
        #if LOOPLAB_TARGET_SCOPE
        try? transfer.publish(dir)
        #endif
    }

    private func imageURL(_ id: String, round: Int?, dir: URL) -> URL {
        let suffix = round.map { "\($0).after.png" } ?? "base.png"
        return dir.appendingPathComponent("out/\(id).\(suffix)")
    }

    func image(_ id: String, round: Int?) -> UIImage? {
        guard UUID(uuidString: id) != nil, let dir = try? prepare() else { return nil }
        return UIImage(contentsOfFile: imageURL(id, round: round, dir: dir).path)
    }

    private func pendingRound(_ record: LoopRecord, dir: URL) -> Int? {
        guard record.state == "waiting", let round = record.round, !round.installID.isEmpty,
              round.installID == LoopBuild.id, round.number > 0,
              !FileManager.default.fileExists(atPath: imageURL(record.ticket.id, round: round.number, dir: dir).path) else { return nil }
        return round.number
    }

    func needsCapture(_ records: [LoopRecord]) -> Bool {
        guard let dir = try? prepare() else { return false }
        return records.contains { pendingRound($0, dir: dir) != nil }
    }

    /// 本机二次读取当前轮次。失去回执、旧安装、上一轮通知和错误页面均不能产生 After。
    /// 同一帧若有多个目标，只编码一次，避免同屏重复截图导致的位置跳动。
    func saveAfter(_ capture: LoopCapture, for records: [LoopRecord], confirmed: Bool = false,
                   restoredLayers: Int? = nil) throws -> Bool {
        // 一次预览只授权当前选中的一条，不能连带确认其他等待中的标注。
        guard !confirmed || records.count == 1 else { throw Failure.changed }
        let dir = try prepare()
        var png: Data?
        var saved = false
        defer {
            #if LOOPLAB_TARGET_SCOPE
            // 图片已写入的项不会再次进入 pendingRound。即使后续项抛错，
            // 也必须为它们发布一次清单。发布失败会保留 transfer.pending，
            // 下一次 prepare 只补发清单，避免重拍已经完成的项。
            if saved { try? transfer.publish(dir) }
            #endif
        }
        for item in records {
            guard let number = pendingRound(item, dir: dir), let latest = record(item.ticket.id, dir: dir),
                  pendingRound(latest, dir: dir) == number else { continue }
            // 每一轮都与首次圈选的底图比较。若只比上一轮，连续几次小幅位移
            // 各自都可能通过，最终画面却已偏离用户标注的位置。
            guard let before = image(item.ticket.id, round: nil) else {
                let message = "原始截图不可读，请先检查标注原图。"
                captureIssues[item.ticket.id] = (number, message)
                if confirmed { throw Failure.mismatch(message) }
                continue
            }
            let result = capture.assess(before: before, ticket: latest.ticket)
            // confirmed 表示用户确认了预览，manualOnly 表示这项差异允许人工判断。
            // 两者同时满足才能放行，页面错误、目标丢失等问题必须先回到正确画面。
            if let message = result.problem, !(confirmed && result.manualOnly) {
                captureIssues[item.ticket.id] = (number, message)
                if confirmed { throw Failure.mismatch(message) }
                continue
            }
            if png == nil { png = capture.image.pngData() }
            guard let png else {
                captureIssues[item.ticket.id] = (number, "无法编码当前画面，请稍后重试复拍。")
                if confirmed { throw Failure.crop }
                continue
            }
            let ticket = latest.ticket
            let evidence = dir.appendingPathComponent("out/\(ticket.id).\(number).match.json")
            var wroteProof = false
            do {
                // 复拍证明描述的是当前帧，不复制原图或历史安装号。先写证明再以 PNG 提交。
                // 只在已采集业务身份的新票据上生成，旧版票据保持兼容。
                if confirmed || ticket.browse != nil || ticket.viewport != nil || ticket.elements?.first?.site != nil {
                    let found = capture.reidentified(ticket)
                    let proof = LLMatch(id: ticket.id, number: number, installID: LoopBuild.id,
                                        browse: ticket.browse == nil ? nil : capture.browse,
                                        identifier: found?.identifier, site: found?.site,
                                        viewport: ticket.viewport == nil ? nil : capture.viewport,
                                        launchID: LoopLaunch.id, launchBrowse: LoopLaunch.browse,
                                        launchViewport: LoopLaunch.viewport,
                                        reflow: result.reflow, manual: confirmed ? true : nil,
                                        restoredLayers: !confirmed && LoopLaunch.viewport == ticket.id ? restoredLayers : nil)
                    try JSONEncoder().encode(proof).write(to: evidence, options: .atomic)
                    wroteProof = true
                }
                try png.write(to: imageURL(ticket.id, round: number, dir: dir), options: .atomic)
                saved = true
                captureIssues.removeValue(forKey: ticket.id)
            } catch {
                // 每条单独提交。清理本次写出的孤立证明，未完成项继续等待下一次自动复拍。
                // 手动确认只针对这一帧，失败后提示用户重新操作，不能沿用旧确认。
                if wroteProof { try? FileManager.default.removeItem(at: evidence) }
                let message = "复拍保存失败，请检查剩余空间后重试。"
                captureIssues[ticket.id] = (number, message)
                if confirmed { throw Failure.mismatch(message) }
            }
        }
        return saved
    }
}

private struct LLMatch: Encodable {
    let id: String
    let number: Int
    let installID: String
    let browse: String?
    let identifier: String?
    let site: String?
    let viewport: LLViewport?
    let launchID: String
    let launchBrowse: String?
    let launchViewport: String?
    let reflow: LoopCapture.Reflow?
    let manual: Bool?
    let restoredLayers: Int?
}
#endif
