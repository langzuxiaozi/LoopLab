import Foundation
import Security

/// 输入变化后旧结果立即失效。高级选项为空时，由命令行查找可复用的登记或唯一候选。
struct DiscoveryRequest: Equatable {
    let project, device, platform, scheme, target, sourceRoot: String
    let revision: Int

    var arguments: [String] {
        var result = ["discover", "--project", project, "--device", device, "--platform", platform]
        for (key, value) in [("--scheme", scheme), ("--target", target), ("--source-root", sourceRoot)]
            where !value.isEmpty {
            result += [key, value]
        }
        return result
    }
}

/// 进度单独写在标准错误中，最终 JSON 保持原协议。只接收已完整写完的行。
struct DiscoveryStep: Equatable, Sendable {
    let number: Int
    let label: String
    static let initial = DiscoveryStep(number: 1, label: "正在读取构建入口与历史登记")

    static func latest(_ data: Data) -> Self? {
        let lines = String(decoding: data, as: UTF8.self).split(separator: "\n", omittingEmptySubsequences: false)
        for line in lines.dropLast().reversed() where line.hasPrefix("LLSTEP ") {
            let fields = line.split(separator: " ", maxSplits: 2)
            if fields.count == 3, let number = Int(fields[1]), (1...5).contains(number) {
                return Self(number: number, label: String(fields[2]))
            }
        }
        return nil
    }
}

struct SigningInfo: Decodable {
    enum Source: String, Decodable { case target, history, choose, invalid }
    let target, bundle, team: String
    let source: Source
    var candidates: [String]

    static func valid(_ id: String) -> Bool {
        id.utf8.count == 10 && id.utf8.allSatisfy { (65...90).contains($0) || (48...57).contains($0) }
    }

    /// 未确认的候选即使只有一个也不能自动选中。手填优先级只在本次主动输入时生效。
    func selected(pick: String, manual: String) -> String? {
        let entered = manual.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        if !entered.isEmpty { return Self.valid(entered) ? entered : nil }
        if !team.isEmpty { return Self.valid(team) ? team : nil }
        return Self.valid(pick) && candidates.contains(pick) ? pick : nil
    }

    /// 自动结果仅作为保存时的校验值传递，不能把它降为 --team 强制覆盖新配置。
    func arguments(for selection: String) throws -> [String] {
        let expected = try JSONEncoder().encode([target, bundle, team])
        return ["--expected-signing", String(decoding: expected, as: UTF8.self)]
            + (selection == team ? [] : ["--team", selection])
    }

    /// 只在无法确定团队时查找未过期的本机开发证书。仅查询公开证书，不访问私钥、
    /// 不读取账号或描述文件。开发者名称末尾的个人标识不能当成证书主体中的团队 OU。
    static func localTeams() -> Set<String> {
        var ids = Set<String>()
        let subject = kSecOIDX509V1SubjectName as String
        let key = kSecPropertyKeyValue as String
        for prefix in ["Apple Development:", "iPhone Developer:"] {
            let query: [String: Any] = [
                kSecClass as String: kSecClassCertificate, kSecReturnRef as String: true,
                kSecMatchLimit as String: kSecMatchLimitAll, kSecMatchValidOnDate as String: Date(),
                kSecMatchSubjectStartsWith as String: prefix
            ]
            var result: CFTypeRef?
            guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
                  let certs = result as? [SecCertificate] else { continue }
            for cert in certs {
                guard let values = SecCertificateCopyValues(cert, [subject] as CFArray, nil) as? [String: Any],
                      let field = values[subject] as? [String: Any],
                      let parts = field[key] as? [[String: Any]] else { continue }
                for part in parts where part[kSecPropertyKeyLabel as String] as? String == kSecOIDOrganizationalUnitName as String {
                    if let id = part[key] as? String, valid(id) { ids.insert(id) }
                }
            }
        }
        return ids
    }
}

/// 命令行与窗口共享同一份事实，窗口不复制写入收件箱的逻辑。
/// 此处只描述命令行输出的最外层，设备协议见 Shared/Wire.swift。
struct WorkspaceSnapshot: Decodable {
    /// 仅显示上一次成功构建的本地诊断摘要，旧版工具和无警告构建不提供此字段。
    struct BuildWarnings: Decodable {
        let count: Int
        let examples: [String]
    }
    var buildWarnings: BuildWarnings?
    var project = ""
    // 旧队列只保存工程根目录。新队列保留用户选中的具体容器，避免同目录下多个工作区混淆。
    var container: String?
    var target: String?
    var sourceRoot: String?
    var scheme = ""
    var bundle = ""
    var device = ""
    var platform = "sim"
    var team = ""
    var synced: Double = 0
    var busy = false
    var message = ""
    var items = [Annotation]()
    var trash: [Annotation]?
    var mcp: CodexBinding?

    var projectInput: String { container.flatMap { $0.isEmpty ? nil : $0 } ?? project }

    /// 与 Tools/loop 的比较顺序一致。即使同一设备的 Scheme 未变，替换容器、App 或
    /// 编辑目录也会让旧操作过期。空串仅用于传输未设置的字段，不改变原有配置文件。
    var scope: [String] {
        [project, scheme, device, platform, team, bundle, container ?? "", target ?? "", sourceRoot ?? ""]
    }

    /// 在对话框里同时确认构建入口和编辑范围。多 Target 工程的 Scheme 可能与应用名不同。
    var projectDetails: String {
        var lines = [projectInput, "Scheme  " + scheme]
        if let target, !target.isEmpty { lines.append("Target  " + target) }
        if !bundle.isEmpty { lines.append(bundle) }
        if let sourceRoot, !sourceRoot.isEmpty { lines.append("可编辑目录  " + sourceRoot) }
        return lines.joined(separator: "\n")
    }
}

/// 遇到多个可行选择时只返回已确定的部分，不能把未完成的解析当成可保存的配置。
struct ProjectDiscovery: Decodable {
    let containers, schemes, targets, sourceRoots: [String]
    let container, scheme, target, bundle, sourceRoot, notice: String
    let history: Bool
    let cached: Bool?
    var signing: SigningInfo?

    var complete: Bool {
        !container.isEmpty && !scheme.isEmpty && !target.isEmpty && !bundle.isEmpty && !sourceRoot.isEmpty
    }

    static func decode(_ data: Data, for request: DiscoveryRequest) throws -> Self {
        let result = try JSONDecoder().decode(Self.self, from: data)
        let invalid = LoopFailure(detail: "工程识别结果与当前选择不匹配，请重新读取。")
        // 每一级只能展示属于本次选择的结果。未解析到产品之前禁止出现团队或源码授权。
        guard result.containers.allSatisfy({ $0.hasPrefix("/") }),
              result.target.isEmpty == result.bundle.isEmpty else { throw invalid }
        var pending = false
        for (value, options, override) in [(result.container, result.containers, ""),
                                            (result.scheme, result.schemes, request.scheme),
                                            (result.target, result.targets, request.target)] {
            guard Set(options).count == options.count, !options.contains("") else { throw invalid }
            if pending {
                guard value.isEmpty, options.isEmpty else { throw invalid }
            } else if value.isEmpty {
                guard options.count > 1 else { throw invalid }
                pending = true
            } else {
                guard options.contains(value), override.isEmpty || override == value else { throw invalid }
            }
        }
        if result.target.isEmpty {
            guard result.signing == nil, result.sourceRoot.isEmpty, result.sourceRoots.isEmpty else { throw invalid }
        } else {
            guard result.sourceRoots.allSatisfy({ $0.hasPrefix("/") }),
                  result.sourceRoot.isEmpty ? !result.sourceRoots.isEmpty : result.sourceRoot.hasPrefix("/") else {
                throw invalid
            }
            if request.platform == "device" {
                guard let info = result.signing, info.target == result.target, info.bundle == result.bundle,
                      info.candidates.allSatisfy(SigningInfo.valid),
                      (info.source == .target || info.source == .history) ? SigningInfo.valid(info.team) : info.team.isEmpty
                else { throw invalid }
            } else if result.signing != nil { throw invalid }
        }
        return result
    }
}

/// 旧工具的快照可能没有 mcp 字段。绑定和批次占用是两种独立的状态。
struct CodexBinding: Decodable {
    let bound: Bool
    let session: String
    let active: Bool
    let sendID: String
    let step: String
    let autoWake: Bool?
    // 早期快照不包含专用线程信息。专用线程始终独占周期同步，暂停时只接受用户手动同步。
    let native: Bool?
    let nativeReady: Bool?
    let nativeMessage: String?
    // 只允许恢复手动同步后未投递的原生批次。旧快照未提供此字段时继续拒绝。
    let nativeCanResume: Bool?

    var ownsQueue: Bool { bound || active }
    var nativePolling: Bool { native == true && nativeReady == true }

    /// 已绑定与已唤醒是两个独立事实。离线或启动期间保留真实状态，不提示用户重复发送。
    var wakeLabel: String {
        if native == true && !nativePolling { return "服务未就绪" }
        return autoWake == true ? "自动唤醒已开启" : "手动领取"
    }
}

struct Destination: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
    let platform: String

    var label: String { name + (platform == "sim" ? " · 模拟器" : " · 真机") }
}

/// 目录按钮只能指向登记 ID。切换只改变当前目标，启动监听必须另行核对绑定的原生线程。
enum ProjectAction: String {
    case select = "切换工程"
    case rename = "重命名"
    case remove = "移除登记"
    case start = "开启后台监听"
    case stop = "停止后台监听"

    var explanation: String {
        switch self {
        case .select: return "切换后保留原项目会话和历史。已同步过的普通工程会继续周期同步设备，原生专用线程需另行开启监听。"
        case .rename: return "修改此设备上的工程显示名称，源文件和工程设置不会改变。"
        case .remove: return "仅从工作台移除此登记。工程文件、任务历史和设备上的应用都会保留。"
        case .start: return "本次登录期间，即使关闭窗口，专用线程也会读取此设备上的新标注与截图，使用本机 Codex 账号自动修改源码、编译和安装。注销后需重新开启。"
        case .stop: return "停止后台自动领取和同步。保留当前会话和历史，可随时手动同步或重新开启。"
        }
    }
}

/// 跨设备目录只保留登记摘要和任务状态。不能通过这份对象构造可验收的 Annotation，
/// 也不接受来自其他设备的目录、截图或原生会话凭据。
struct ProjectCatalog: Decodable {
    struct Registration: Decodable, Identifiable {
        let id, name, projectPath, scheme, bundle, device, platform: String
        let container, target, sourceRoot: String?
        let selected: Bool
        let synced: Double
        let items: [Entry]

        var path: String { container.flatMap { $0.isEmpty ? nil : $0 } ?? projectPath }
        var deviceKey: String { platform + "/" + device }
        var shortDevice: String { (platform == "sim" ? "模拟器" : "真机") + " · " + device.suffix(6) }
        var details: String {
            [path, "Scheme  " + scheme, target.map { "Target  " + $0 }, bundle,
             sourceRoot.map { "可编辑目录  " + $0 }, shortDevice].compactMap { $0 }.joined(separator: "\n")
        }
    }

    struct Entry: Decodable, Identifiable {
        let id, note, state: String
        let page, sendID: String?
        let round: Int?
        let created: Double
        var stage: TicketStage { TicketStage(rawValue: state) ?? .unknown }
    }

    struct Background: Decodable {
        // 启用、进程在运行、握手完毕是三种独立事实。终端在监听也不能显示成后台就绪。
        let supported, enabled, running, ready, terminal: Bool
        let message: String
        let scopeID: String?
        var managed: Bool { enabled || running }
        var title: String {
            if terminal { return "终端正在监听" }
            if managed { return ready ? "后台监听已就绪" : (running ? "后台正在连接" : "后台未运行") }
            return supported ? "后台监听未开启" : "后台监听不可用"
        }
    }

    struct Row: Identifiable {
        let app: Registration
        let entry: Entry
        // 手机标注 ID 仅在各自队列内唯一。按工程与设备的完整登记 ID 区分跨设备条目。
        var id: String { app.id + "/" + entry.id }
    }

    let apps: [Registration]
    let background: Background
    let addedID: String?
    let warning: String?
    private let orderedRows: [Row]
    var current: Registration? { apps.first(where: \.selected) }

    /// 一次快照只按创建时间排序一次，在 CLI 返回后的后台解码阶段完成。后续搜索和心跳刷新
    /// 只线性过滤，避免每输入一个字就在主线程重新排序整份跨设备历史。
    private enum CodingKeys: CodingKey { case apps, background, addedID, warning }

    init(from decoder: Decoder) throws {
        let data = try decoder.container(keyedBy: CodingKeys.self)
        apps = try data.decode([Registration].self, forKey: .apps)
        background = try data.decode(Background.self, forKey: .background)
        addedID = try data.decodeIfPresent(String.self, forKey: .addedID)
        warning = try data.decodeIfPresent(String.self, forKey: .warning)
        orderedRows = apps.flatMap { app in
            app.items.map { Row(app: app, entry: $0) }
        }.sorted { $0.entry.created > $1.entry.created }
    }

    static func decode(_ raw: Data) throws -> Self {
        guard let result = try? JSONDecoder().decode(Self.self, from: raw),
              Set(result.apps.map(\.id)).count == result.apps.count,
              result.apps.filter(\.selected).count <= 1,
              result.apps.allSatisfy({ app in
                  !app.id.isEmpty && !app.device.isEmpty && ["device", "sim"].contains(app.platform)
                      && Set(app.items.map(\.id)).count == app.items.count
                      && app.items.allSatisfy { UUID(uuidString: $0.id) != nil }
              }) else {
            throw LoopFailure(detail: "工程登记或任务记录不一致，请刷新目录后重试。")
        }
        return result
    }

    /// 目录和主窗口分别读快照。设备切换期间，禁止用旧目录上的按钮操作另一个应用。
    /// Team ID 不展示，真正写入时仍由 CLI 在锁内比较包含签名团队的全部九个字段。
    func matches(_ snapshot: WorkspaceSnapshot) -> Bool {
        guard let app = current else { return snapshot.device.isEmpty && snapshot.bundle.isEmpty }
        return (background.scopeID == nil || background.scopeID == app.id)
            && app.device == snapshot.device && app.platform == snapshot.platform
            && app.bundle == snapshot.bundle && app.scheme == snapshot.scheme
            && app.projectPath == snapshot.project && (app.container ?? "") == (snapshot.container ?? "")
            && (app.target ?? "") == (snapshot.target ?? "") && (app.sourceRoot ?? "") == (snapshot.sourceRoot ?? "")
    }

    /// 只依赖两份只读快照，避免为检查按钮状态触发新的 CLI 调用。对齐 CLI 的在途限制，
    /// 未展示的会话所有者、签名、同步错误仍由 CLI 在写入时检查。
    func allows(_ action: ProjectAction, app: Registration, snapshot: WorkspaceSnapshot) -> Bool {
        let resuming = action == .start && snapshot.mcp?.nativeCanResume == true
        guard matches(snapshot), !snapshot.busy, snapshot.mcp?.active != true || resuming,
              let target = apps.first(where: { $0.id == app.id }),
              target.selected == app.selected, target.name == app.name else { return false }
        switch action {
        case .rename: return true
        case .remove:
            return !target.selected && !target.items.contains { $0.stage.group == .sent }
        case .select:
            return !target.selected && !background.terminal && !background.managed
                && !snapshot.items.contains { $0.stage.group == .sent }
                && !apps.contains { $0.items.contains { $0.stage.inProgress } }
        case .start, .stop:
            guard target.selected, background.supported,
                  !snapshot.items.contains(where: { $0.stage.inProgress }),
                  !target.items.contains(where: { $0.stage.inProgress }) else { return false }
            // 即使会话已被外部清空，仍应允许停止已载入的后台服务。
            if action == .stop { return background.managed }
            return !background.terminal && !background.managed && snapshot.mcp?.native == true
                && snapshot.mcp?.bound == true && snapshot.mcp?.session.isEmpty == false
        }
    }

    /// 先按工程、设备过滤，再使用本地摘要搜索。输入关键词不读取截图或触发设备同步。
    func rows(project: String?, device: String?, group: TicketGroup?, search: String) -> [Row] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        if query.isEmpty && group == nil && project == nil && device == nil { return orderedRows }
        let matchedApps = Set(apps.filter { app in
            !query.isEmpty && [app.name, app.path, app.bundle, app.scheme, app.target, app.shortDevice]
                .contains { $0?.localizedCaseInsensitiveContains(query) == true }
        }.map(\.id))
        return orderedRows.filter { row in
            let entry = row.entry
            guard (project == nil || project == row.app.id), (device == nil || device == row.app.deviceKey),
                  (group == nil || entry.stage.group == group) else { return false }
            return query.isEmpty || matchedApps.contains(row.app.id)
                || [entry.note, entry.page, entry.sendID, entry.stage.label].contains {
                    $0?.localizedCaseInsensitiveContains(query) == true
                }
        }
    }
}

struct Annotation: Decodable, Identifiable {
    let ticket: LLTicket
    let report: LLReport
    let folder: String
    let pending: String?
    var pendingSubmission: String? = nil

    var id: String { ticket.id }
    var isAsk: Bool { ticket.kind == "ask" }
    var current: LLRound? { report.rounds.last }
    var stage: TicketStage { TicketStage(rawValue: report.state) ?? .unknown }
    var group: TicketGroup { stage.group }
    var canReview: Bool { (stage == .review || stage == .answered) && current != nil }
    var key: String { "\(id):\(current?.number ?? 0)" }

    /// 只查找已经随快照到达的字段，输入搜索词不会触发文件访问或重新建立源码索引。
    func matches(_ query: String) -> Bool {
        guard !query.isEmpty else { return true }
        let values = [ticket.note, ticket.page, ticket.screen, ticket.targetName, report.currentSend, pending]
        return values.contains { $0?.localizedCaseInsensitiveContains(query) == true }
            || report.primaryLocations.contains { $0.caption.localizedCaseInsensitiveContains(query) }
            || report.rounds.contains { $0.sendID?.localizedCaseInsensitiveContains(query) == true }
    }

    // 标注图只用于展示问题，干净底图用于滑动对比。未经回执的轮次不加入版本菜单。
    var markedURL: URL { path("\(id).png") }
    var baseURL: URL { path("\(id).base.png") }
    var versions: [Version] {
        [Version(number: 0, url: baseURL)] + report.capturedRounds.map { round in
            return Version(number: round.number, url: path("\(id).\(round.number).after.png"))
        }
    }

    private func path(_ file: String) -> URL {
        URL(fileURLWithPath: folder, isDirectory: true).appendingPathComponent(file)
    }
}

struct Version: Identifiable, Hashable {
    let number: Int
    let url: URL
    var id: Int { number }
    var title: String { number == 0 ? "初始画面" : "第 \(number) 轮" }
}

/// 只将具有相同待办行为的状态归组。展示层仍区分「已送出」「已安装」「已复拍」。
enum TicketGroup: String, CaseIterable {
    case review = "待你确认"
    case failure = "需要处理"
    case sent = "已发送"
    case draft = "待发送"
    case closed = "已完成"
    case inactive = "已撤销、停止或未验证"
}

enum TicketStage: String {
    case draft, sent, working, stopping, stopped, withdrawn, building, waiting, review, answered, accepted, unverified, failed, unknown

    /// 已发出的任务可能尚未领取。此时可以启动监听，但实际处理、构建和复拍期间禁止切换。
    var inProgress: Bool { self == .working || self == .stopping || self == .building || self == .waiting }

    var group: TicketGroup {
        switch self {
        case .draft: return .draft
        case .sent, .working, .stopping, .building, .waiting: return .sent
        case .stopped, .withdrawn, .unverified: return .inactive
        case .review, .answered: return .review
        case .accepted: return .closed
        case .failed, .unknown: return .failure
        }
    }

    var label: String {
        switch self {
        case .draft: return "待发送"
        case .sent: return "等待 Codex"
        case .working: return "Codex 处理中"
        case .withdrawn: return "已撤销发送"
        case .stopping: return "正在停止 · 等待确认"
        case .stopped: return "已停止"
        case .building: return "构建与安装中"
        case .waiting: return "等待匹配页面"
        case .review: return "待验收"
        case .answered: return "已回复"
        case .accepted: return "已完成"
        case .unverified: return "已结束 · 未验证"
        case .failed: return "处理失败"
        case .unknown: return "未知状态"
        }
    }
}

struct LoopFailure: LocalizedError {
    let detail: String
    var errorDescription: String? { detail }
}

enum LoopClient {
    /// 从 App 的实际位置寻找入口，禁止使用 Finder 启动时不可预测的当前目录。
    static var root: URL? {
        let environment = ProcessInfo.processInfo.environment
        var folder = environment["LOOPLAB_ROOT"].map { URL(fileURLWithPath: $0) } ?? Bundle.main.bundleURL
        for _ in 0..<6 {
            if FileManager.default.isExecutableFile(atPath: folder.appendingPathComponent("Tools/loop").path) {
                return folder
            }
            folder.deleteLastPathComponent()
        }
        return nil
    }

    static func snapshot() async throws -> WorkspaceSnapshot {
        let raw = try await invoke(["snapshot"], timeout: 15)
        do {
            let value = try JSONDecoder().decode(WorkspaceSnapshot.self, from: raw)
            // SwiftUI 的 ForEach 与决定操作都依赖唯一 ID。残缺、重复或错配的记录不能进入操作界面。
            guard Set(value.items.map(\.id)).count == value.items.count,
                  value.items.allSatisfy({ item in
                      let rounds = item.report.rounds.map(\.number)
                      return item.ticket.id == item.report.id
                          && UUID(uuidString: item.id) != nil
                          && item.folder.hasPrefix("/")
                          && rounds.allSatisfy { $0 > 0 }
                          && Set(rounds).count == rounds.count
                  }) else {
                throw LoopFailure(detail: "发现不一致的标注或轮次，已暂停操作。请检查记录后重新同步。")
            }
            return value
        } catch let error as LoopFailure {
            throw error
        } catch {
            throw LoopFailure(detail: "无法读取收件箱。请确认 Mac 客户端和工具使用同一版本。")
        }
    }

    static func devices() async throws -> [Destination] {
        let raw = try await invoke(["devices"], timeout: 30)
        return try JSONDecoder().decode([Destination].self, from: raw)
    }

    /// 将项目登记、设备分组和历史摘要的解析留在主执行器之外。目录刷新不扫描实际设备。
    static func projects(_ arguments: [String] = ["projects"], scope: [String]? = nil,
                         session: String? = nil) async throws -> ProjectCatalog {
        let data = try await invoke(arguments, scope: scope, session: session,
                                    timeout: arguments.first == "projects" ? 15 : 1800)
        return try ProjectCatalog.decode(data)
    }

    static func discover(_ request: DiscoveryRequest, refresh: Bool,
                         progress: @escaping @MainActor @Sendable (DiscoveryStep) -> Void) async throws -> ProjectDiscovery {
        let arguments = request.arguments + ["--progress", refresh ? "--refresh" : "--cache"]
        let raw = try await invoke(arguments, timeout: 300, progress: progress)
        var result = try ProjectDiscovery.decode(raw, for: request)
        if let info = result.signing, info.team.isEmpty {
            try Task.checkCancellation()
            await progress(DiscoveryStep(number: 5, label: "正在查找本机开发证书中的可选团队"))
            result.signing?.candidates = Set(info.candidates).union(SigningInfo.localTeams()).sorted()
        }
        return result
    }

    /// Finder 不会加载用户的交互式 shell。优先保留现有 PATH 和普通 npm 全局安装，
    /// 再按版本从高到低补齐缺少的 node 或 codex，不读取或执行 shell 配置。
    static func commandPath(original: String, home: String, needsNode: Bool) -> String {
        let extra = [home + "/.npm-global/bin", home + "/.local/bin", "/opt/homebrew/bin", "/usr/local/bin"]
        var paths = original.split(separator: ":").map(String.init) + extra
        let files = FileManager.default
        if needsNode {
            var missing = ["node", "codex"].filter { name in
                !paths.contains(where: { files.isExecutableFile(atPath: $0 + "/" + name) })
            }
            guard !missing.isEmpty else { return paths.joined(separator: ":") }
            let versions = URL(fileURLWithPath: home).appendingPathComponent(".nvm/versions/node")
            let bins = (try? files.contentsOfDirectory(at: versions, includingPropertiesForKeys: nil)) ?? []
            let candidates = bins
                .filter({ $0.lastPathComponent.range(of: "^v[0-9]+(\\.[0-9]+){2}$", options: .regularExpression) != nil })
                .sorted(by: { $0.lastPathComponent.compare($1.lastPathComponent, options: .numeric) == .orderedDescending })
            for directory in candidates {
                let bin = directory.appendingPathComponent("bin").path
                let count = missing.count
                missing.removeAll { files.isExecutableFile(atPath: bin + "/" + $0) }
                if missing.count < count { paths.append(bin) }
                if missing.isEmpty { break }
            }
        }
        return paths.joined(separator: ":")
    }

    /// 使用参数数组传递路径与备注，绝不拼接 shell。所有命令在非主执行器等待。
    /// 将两个通道分开写入本次私有临时目录，规避 xcodebuild 大量输出塞满管道后相互等待。
    /// 终止操作只针对本次创建的进程，不向系统内其他 CLI 或 Xcode 进程发送信号。
    @discardableResult
    static func invoke(_ arguments: [String], scope: [String]? = nil, session: String? = nil,
                       timeout: TimeInterval = 1800,
                       progress: (@MainActor @Sendable (DiscoveryStep) -> Void)? = nil) async throws -> Data {
        guard let root else {
            throw LoopFailure(detail: "找不到 Tools/loop。请在 LoopLab 工程内运行客户端。")
        }
        try Task.checkCancellation()
        let files = FileManager.default
        let scratch = files.temporaryDirectory.appendingPathComponent("loop-client-" + UUID().uuidString)
        try files.createDirectory(at: scratch, withIntermediateDirectories: false,
                                  attributes: [.posixPermissions: 0o700])
        defer { try? files.removeItem(at: scratch) }
        func makeStream(_ name: String) throws -> FileHandle {
            let url = scratch.appendingPathComponent(name)
            guard files.createFile(atPath: url.path, contents: nil, attributes: [.posixPermissions: 0o600]) else {
                throw LoopFailure(detail: "无法创建本地命令输出，检查磁盘空间后重试。")
            }
            return try FileHandle(forUpdating: url)
        }
        let output = try makeStream("output")
        defer { try? output.close() }
        let errors = try makeStream("errors")
        defer { try? errors.close() }

        let process = Process()
        process.currentDirectoryURL = root
        process.executableURL = root.appendingPathComponent("Tools/loop")
        process.arguments = arguments
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = errors
        // 从 Finder 启动时 PATH 往往只有系统目录。CLI 仍可通过用户显式提供的路径找到 Codex。
        var environment = ProcessInfo.processInfo.environment
        let home = files.homeDirectoryForCurrentUser.path
        // 明确启用线程通知后，sync 也会调用当前用户已有的 Codex CLI。
        environment["PATH"] = commandPath(original: environment["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin",
                                          home: home, needsNode: ["run", "retry", "sync", "background"].contains(arguments.first ?? ""))
        // 从终端启动工作台时也会继承终端的环境变量。先清掉旧值，再按本次操作填写，
        // 否则同一条按钮指令可能因工作台的启动方式不同而带上另一份工程或会话信息。
        environment.removeValue(forKey: "LOOPLAB_SCOPE")
        environment.removeValue(forKey: "LOOPLAB_SESSION")
        if arguments.first == "release-session" || arguments == ["background", "start"] {
            guard let session, !session.isEmpty else { throw LoopFailure(detail: "缺少已确认的会话标识。") }
            environment["LOOPLAB_SESSION"] = session
        } else if arguments == ["background", "stop"], let session, !session.isEmpty {
            environment["LOOPLAB_SESSION"] = session
        }
        // 写操作必须绑定用户刚刚看到的配置。CLI 在拿到跨进程锁后再次校验，
        // 防止终端同时切换设备导致写入或安装到另一个项目。
        let readOnly = ["snapshot", "devices", "inspect", "signing-info", "discover", "projects"].contains(arguments.first ?? "")
        // 管理命令在写入后也返回目录，是否解析输出不能再被用来判定是否授权写入。
        let readsOutput = readOnly || returnsCatalog(arguments)
        if !readOnly && arguments.first != "configure" {
            guard let scope, scope.count == 9 else {
                throw LoopFailure(detail: "缺少确认过的项目和设备信息，已停止操作。")
            }
            environment["LOOPLAB_SCOPE"] = String(decoding: try JSONEncoder().encode(scope), as: UTF8.self)
        }
        process.environment = environment
        try Task.checkCancellation()
        try process.run()
        // 超时衡量一次调用经历了多久。使用系统运行时间，用户校准日历时间时
        // 不会改变等待期限。循环中的 sleep 会让出执行器，也提供了响应取消的机会。
        let deadline = ProcessInfo.processInfo.systemUptime + timeout
        var lastStep: DiscoveryStep?
        do {
            while process.isRunning {
                if ProcessInfo.processInfo.systemUptime >= deadline {
                    throw LoopFailure(detail: "操作超时。请检查设备或 Codex 的连接状态后重试。")
                }
                // 独立读取当前命令的短进度记录，绝不移动子进程正在写入的文件偏移。
                if let progress, let data = try? Data(contentsOf: scratch.appendingPathComponent("errors")),
                   let step = DiscoveryStep.latest(data), step != lastStep {
                    try Task.checkCancellation()
                    lastStep = step
                    await progress(step)
                }
                try await Task.sleep(for: .milliseconds(progress == nil ? 90 : 55))
            }
            try Task.checkCancellation()
        } catch {
            if process.isRunning { process.terminate() }
            throw error
        }
        if process.terminationStatus != 0 {
            let length = try errors.seekToEnd()
            try errors.seek(toOffset: length > 4096 ? length - 4096 : 0)
            let data = try errors.read(upToCount: 4096) ?? Data()
            var text = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            if progress != nil {
                text = text.components(separatedBy: "\n").filter { !$0.hasPrefix("LLSTEP ") }.joined(separator: "\n")
            }
            throw LoopFailure(detail: text.isEmpty ? "操作未完成（\(process.terminationStatus)）。" : text)
        }
        guard readsOutput else { return Data() }
        let length = try output.seekToEnd()
        guard length <= 32 * 1024 * 1024 else {
            throw LoopFailure(detail: "本地记录过大，暂时无法显示。")
        }
        try output.seek(toOffset: 0)
        return try output.readToEnd() ?? Data()
    }

    static func returnsCatalog(_ arguments: [String]) -> Bool {
        ["projects", "project-add", "project-select", "project-rename", "project-remove", "background"]
            .contains(arguments.first ?? "")
    }
}
