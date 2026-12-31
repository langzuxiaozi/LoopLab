import SwiftUI

enum Approval: String, Identifiable {
    case run = "交给 Codex 处理"
    case retry = "重试失败任务"
    case automatic = "启用自动处理"
    case install = "安装开发副本"
    case release = "解除当前会话绑定"

    var id: String { rawValue }

    var explanation: String {
        switch self {
        case .release:
            return "解除后，此项目将不再由当前 Codex 会话领取标注。已保存的标注和历史记录会保留，自动处理保持关闭。"
        case .install:
            return "将构建开发副本，安装并打开所选设备上的同一应用。请先确认设备与项目。"
        case .automatic:
            return "本次打开窗口期间，会自动将此项目已发送的标注和截图交给 Codex。修复请求会修改项目源文件，并自动构建和安装到所选设备。"
        case .run, .retry:
            return "将使用本机 Codex 账号处理\(self == .run ? "所有已发送的标注" : "失败的任务")，包含截图和相关上下文。修复请求会修改项目源文件，并自动构建和安装到所选设备。"
        }
    }
}

/// 所有跨栏状态由一个主执行器维护。窗口只发出明确指令，设备文件由 CLI 统一读写。
@MainActor
final class Workspace: ObservableObject {
    @Published private(set) var snapshot = WorkspaceSnapshot()
    @Published private(set) var destinations = [Destination]()
    @Published private(set) var ready = false
    @Published private(set) var requestingStop = false
    @Published private(set) var activeCommand: String?
    @Published private(set) var issue: String?
    // 短暂的读取或同步失败随连接恢复清除。独立保存，不能覆盖安装、改码或验收等操作的错误。
    @Published private var snapshotIssue: String?
    @Published private var syncIssue: String?
    @Published private(set) var automatic = false
    @Published var showSetup = false
    @Published var showProjects = false
    @Published var showRegistration = false
    @Published private(set) var catalog: ProjectCatalog?
    @Published private(set) var catalogIssue: String?
    @Published private(set) var readingProjects = false
    @Published var approval: Approval?
    @Published var selection: String?
    @Published var search = ""
    @Published var deviceError: String?
    @Published var findingDevices = false
    @Published var comments = [String: String]()
    @Published var verifiedImageKey: String?
    @Published var reloadToken = 0

    private var operation: Task<Void, Never>?
    private var readingSnapshot: Int?
    private var refreshSequence = 0
    private var nextSync = Date.distantPast
    private var nextCatalog = Date.distantPast
    private var retryDelay: TimeInterval = 0
    private var authorization: [String]?
    private var confirmedSession: String?

    var busy: Bool { activeCommand != nil || snapshot.busy }
    var visibleIssue: String? { issue ?? snapshotIssue ?? syncIssue }
    var canAct: Bool { ready && !busy && !snapshot.device.isEmpty }
    var hasPending: Bool { snapshot.items.contains { $0.stage == .sent } }
    var sessionOwnsQueue: Bool { snapshot.mcp?.ownsQueue == true }
    var sessionActive: Bool { snapshot.mcp?.active == true }
    var awaitingPage: Bool { snapshot.items.contains { $0.stage == .waiting } }
    var canConfigure: Bool { ready && !busy && !sessionActive && !hasPending && !awaitingPage && snapshot.mcp?.native != true }
    var canRun: Bool { canAct && !sessionOwnsQueue && !snapshot.items.contains { $0.stage == .failed || $0.stage == .waiting } }

    /// 同步不受绑定影响。处理、重试、安装、解绑会改变持有关系或设备内容，确认前后均需检查。
    func allows(_ action: Approval) -> Bool {
        guard canAct else { return false }
        switch action {
        case .run: return canRun
        case .automatic, .retry: return !sessionOwnsQueue
        case .install: return !sessionActive && !awaitingPage
        case .release:
            return snapshot.mcp?.bound == true && !sessionActive && snapshot.mcp?.session.isEmpty == false
                && (snapshot.mcp?.native != true || catalog?.background.managed == false)
        }
    }

    var deviceLabel: String {
        if snapshot.device.isEmpty { return "选择设备" }
        return destinations.first { $0.id == snapshot.device }?.name ??
            ((snapshot.platform == "sim" ? "模拟器" : "真机") + " · " + snapshot.device.suffix(6))
    }

    var displayed: [Annotation] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        let entries = snapshot.items.filter { $0.matches(query) }
        return TicketGroup.allCases.flatMap { group in entries.filter { $0.group == group } }
    }

    var selected: Annotation? { displayed.first { $0.id == selection } ?? displayed.first }

    /// 切换项是一次纯导航。搜索可能隐藏同批标注，所以在本人点按后清空筛选，
    /// 再定位下一条需要决定的任务。不会自动提交、也不会复用上一项的图片校验。
    func nextReview(after item: Annotation) -> Annotation? {
        guard let batch = item.report.currentSend else { return nil }
        let items = snapshot.items.filter {
            $0.id != item.id && $0.canReview && $0.report.currentSend == batch
        }
        return items.first(where: { $0.ticket.created < item.ticket.created }) ?? items.first
    }

    func showNextReview(after item: Annotation) {
        guard selected?.key == item.key, let other = nextReview(after: item) else { return }
        verifiedImageKey = nil
        if !other.matches(search.trimmingCharacters(in: .whitespacesAndNewlines)) { search = "" }
        selection = other.id
    }

    func move(_ step: Int) {
        let rows = displayed
        guard let current = selected, let index = rows.firstIndex(where: { $0.id == current.id }),
              rows.indices.contains(index + step) else { return }
        selection = rows[index + step].id
    }

    func refreshDevices() async {
        guard !findingDevices else { return }
        findingDevices = true
        deviceError = nil
        defer { findingDevices = false }
        do {
            destinations = try await LoopClient.devices()
        } catch is CancellationError {
            return
        } catch {
            deviceError = error.localizedDescription
        }
    }

    /// snapshot 为短只读命令。与耗时构建并行时，仍能看到 CLI 刷新的真实进度。
    /// 每次新操作都会使尚未完成的旧快照失效，防止切换目标后旧设备数据显示在新项目下。
    func refresh() async {
        let sequence = refreshSequence
        // 同一版本最多进行一次读取。旧版本尚在读取时，新操作结束后的快照不能被跳过。
        guard readingSnapshot != sequence else { return }
        readingSnapshot = sequence
        // MainActor 一次执行一段代码，遇到 await 时仍会让其他任务进入。
        // 若新一轮读取已经开始，先前请求的 defer 只能清理自己留下的标记。
        defer { if readingSnapshot == sequence { readingSnapshot = nil } }
        do {
            let incoming = try await LoopClient.snapshot()
            guard sequence == refreshSequence, !Task.isCancelled else { return }
            snapshotIssue = nil
            // 换目标、专用服务开始接管，或其他窗口已同步成功时，先前重试计划不再适用。
            if snapshot.scope != incoming.scope || incoming.mcp?.native == true
                || incoming.synced > snapshot.synced {
                clearSyncFailure()
            }
            if snapshot.scope != incoming.scope {
                disarm()
                comments.removeAll()
                search = ""
                selection = nil
                verifiedImageKey = nil
                catalog = nil
                catalogIssue = nil
                nextCatalog = .distantPast
                nextSync = Date.now.addingTimeInterval(4)
            }
            snapshot = incoming
            if sessionOwnsQueue { disarm() }
            ready = true
            if !displayed.contains(where: { $0.id == selection }) { selection = displayed.first?.id }
        } catch is CancellationError {
            return
        } catch {
            guard sequence == refreshSequence, !Task.isCancelled else { return }
            ready = false
            snapshotIssue = "工作区暂时无法读取，正在重试。\(error.localizedDescription)"
            disarm()
        }
    }

    /// 仅同步已经安装过的项目。自动模式每次重开、目标变化或发生异常后都需重新确认。
    func observe() async {
        while !Task.isCancelled {
            await refresh()
            guard !Task.isCancelled else { return }
            if Date() >= nextCatalog { reloadProjects() }
            // 原生监听停止后仍保留会话。此时周期同步也要停止，防止窗口接手已暂停的设备。
            if canAct, !showSetup, !showProjects, approval == nil, issue == nil, snapshot.mcp?.native != true,
               snapshot.synced > 0 || !snapshot.items.isEmpty, Date() >= nextSync {
                if automatic && hasPending && canRun {
                    perform(["run"], label: "Codex 处理中", background: true)
                } else {
                    perform(["sync"], label: "同步中", background: true)
                }
            }
            do { try await Task.sleep(for: .seconds(2)) } catch { return }
        }
    }

    /// 切换筛选和阅读其他设备摘要不会同步手机或改变写入目标。仅当前工程能进入验收详情。
    func openProjects() {
        showProjects = true
        reloadProjects()
    }

    func openItem(_ row: ProjectCatalog.Row) {
        guard ready, catalog?.current?.id == row.app.id, catalog?.matches(snapshot) == true,
              snapshot.items.contains(where: { $0.id == row.entry.id }) else {
            issue = "此工程或任务已发生变化，请刷新后查看。"
            return
        }
        // 已经显示的同一项不会重新运行图片解码任务，不能误删该项已完成的图片验证。
        if selected?.id != row.entry.id { verifiedImageKey = nil }
        search = ""
        selection = row.entry.id
        showProjects = false
    }

    /// 目录独立读取，窗口打开时随观察循环每四秒更新，折叠时降频。慢读取不占写入通道，
    /// 也不能在用户操作完成后用旧设备的目录覆盖最新结果。
    func reloadProjects() {
        guard ready, !readingProjects, activeCommand == nil else { return }
        readingProjects = true
        let sequence = refreshSequence
        let scope = snapshot.scope
        Task { [weak self] in
            defer { self?.readingProjects = false }
            do {
                let result = try await LoopClient.projects()
                guard let self, sequence == refreshSequence, scope == snapshot.scope else { return }
                applyCatalog(result)
            } catch {
                guard let self, sequence == refreshSequence, scope == snapshot.scope else { return }
                catalogIssue = error.localizedDescription
                nextCatalog = Date().addingTimeInterval(8)
            }
        }
    }

    private func applyCatalog(_ result: ProjectCatalog) {
        guard result.matches(snapshot) else {
            catalogIssue = "当前工程已更改，正在重新读取目录。"
            nextCatalog = .distantPast
            return
        }
        catalogIssue = result.warning
        catalog = result
        nextCatalog = Date().addingTimeInterval(showProjects ? 4 : 30)
    }

    /// 即使确认框留在屏幕上，本地快照也可能被命令行切换。执行前再次检查目标和会话，
    /// 并将对应的 scope 和 session 交给持有跨进程锁的 CLI 进行最后校验。
    func allows(_ action: ProjectAction, for app: ProjectCatalog.Registration) -> Bool {
        ready && activeCommand == nil && (catalogIssue == nil || action == .stop)
            && catalog?.allows(action, app: app, snapshot: snapshot) == true
    }

    func manage(_ action: ProjectAction, app: ProjectCatalog.Registration,
                scope: [String], session: String?, name: String) {
        guard scope == snapshot.scope, session == snapshot.mcp?.session, allows(action, for: app) else {
            issue = "工程、设备或会话状态已变化。请刷新后重新确认。"
            return
        }
        let arguments: [String]
        switch action {
        case .select:
            disarm()
            arguments = ["project-select", app.id]
        case .rename:
            let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return }
            arguments = ["project-rename", app.id, "--", trimmed]
        case .remove: arguments = ["project-remove", app.id]
        case .start: arguments = ["background", "start"]
        case .stop: arguments = ["background", "stop"]
        }
        perform(arguments, label: action.rawValue, session: session)
    }

    func ask(_ action: Approval) {
        guard allows(action) else { return }
        authorization = snapshot.scope
        confirmedSession = snapshot.mcp?.session
        approval = action
    }

    func approve(_ action: Approval) {
        guard allows(action), authorization == snapshot.scope,
              action != .release || confirmedSession == snapshot.mcp?.session else {
            issue = "项目、设备或会话已变化，请重新确认。"
            return
        }
        switch action {
        case .install: perform(["install"], label: "正在安装")
        case .run: perform(["run"], label: "Codex 处理中")
        case .retry: perform(["retry"], label: "重试中")
        case .release:
            disarm()
            perform(["release-session"], label: "正在解除绑定", session: confirmedSession)
        case .automatic:
            automatic = true
            nextSync = .distantPast
        }
    }

    func disarm() { automatic = false }
    func clearIssue() {
        // 只关闭可见的提示。关闭同步提示不缩短退避时间，避免离线时连续请求设备。
        if issue != nil { issue = nil }
        else if snapshotIssue != nil { snapshotIssue = nil }
        else { syncIssue = nil }
    }

    private func clearSyncFailure() {
        retryDelay = 0
        syncIssue = nil
    }

    func configure(_ app: ProjectDiscovery, destination: Destination, team: String?, registerOnly: Bool = false) {
        guard app.complete, !sessionActive, registerOnly || canConfigure else { return }
        if !registerOnly { disarm() }
        // 保存精确的构建入口与应用，避免重新解析原目录时误选后来加入的工作区。
        var arguments = [registerOnly ? "project-add" : "configure",
                         "--project", app.container, "--scheme", app.scheme, "--device", destination.id,
                         "--platform", destination.platform, "--target", app.target,
                         "--source-root", app.sourceRoot, "--expected-bundle", app.bundle]
        // 模拟器完全跳过签名路径。保存真机前传回预览目标，CLI 会在独占锁内再检查一次。
        if destination.platform == "device" {
            guard let signing = app.signing, let team, SigningInfo.valid(team) else { return }
            do { arguments += try signing.arguments(for: team) }
            catch {
                issue = "无法核对团队预览，请重新读取。"
                return
            }
        }
        perform(arguments, label: registerOnly ? "登记工程" : "连接项目")
    }

    /// 与发送、验收使用相同的作用域锁。只传票据身份，绝不让界面指定文件路径。
    func recycle(_ request: LLTrashRequest, scope: [String]) {
        guard ready, snapshot.scope == scope else { return }
        do {
            let data = try JSONEncoder().encode(request)
            let args = ["recycle", String(decoding: data, as: UTF8.self)]
            if request.action == .stop {
                guard !requestingStop else { return }
                // 本地运行期间 operation 持有锁。只投递本次停止请求，不取消窗口的构建或同步进程。
                requestingStop = true
                issue = nil
                Task { [weak self] in
                    guard let self else { return }
                    defer { self.requestingStop = false }
                    do { _ = try await LoopClient.invoke(args, scope: scope, timeout: 90) }
                    catch { if self.snapshot.scope == scope { self.issue = error.localizedDescription } }
                    self.refreshSequence += 1
                    await self.refresh()
                }
                return
            }
            guard canAct else { return }
            let label = request.action == .withdraw ? "撤销发送" : request.action == .resend ? "重新发送"
                : request.restore ? "恢复记录" : "移入最近删除"
            perform(args, label: label)
        } catch {
            issue = "无法生成记录清单，请重新选择。"
        }
    }

    func sync() {
        reloadToken += 1
        perform(["sync"], label: "同步中")
    }

    func send(_ item: Annotation) {
        guard item.stage == .draft, selected?.id == item.id else { return }
        perform(["send", item.id], label: "加入待处理队列")
    }

    func abandon(_ item: Annotation, scope: [String]) {
        // 确认期间用户可能切换条目或已经收到了复拍，不能重新读取新一轮编号代替原值。
        guard canAct, snapshot.scope == scope, selected?.key == item.key,
              selected?.stage == .waiting, let round = item.current, !round.installID.isEmpty else { return }
        perform(["abandon", item.id, String(round.number), round.installID], label: "结束本轮复拍")
    }

    func decide(_ item: Annotation, accept: Bool) {
        guard item.canReview, selected?.key == item.key, let current = item.current else { return }
        let comment = comments[item.key, default: ""].trimmingCharacters(in: .whitespacesAndNewlines)
        // 接受 Fix 时，用户必须已看到本轮真实 After。旧轮、未加载、解码失败均不能替代。
        if accept && item.stage == .review && verifiedImageKey != item.key { return }
        if !accept && comment.isEmpty { return }
        if !accept && comment.unicodeScalars.count > 2_000 {
            issue = "退回原因请控制在 2,000 个字符内。"
            return
        }
        let args = [accept ? "accept" : "return", item.id, String(current.number)] + (accept ? [] : ["--", comment])
        perform(args, label: accept ? "记录验收决定" : "提交补充说明", consumed: item.key)
    }

    func cancel() {
        disarm()
        operation?.cancel()
    }

    /// 只有后台 sync 允许按 8、16、32、60 秒的间隔重试，使用原有观察循环，不新建并发计时器。
    /// 直接编辑、构建安装与本人决定等命令失败时仍暂停自动处理，避免重复写入。
    private func perform(_ arguments: [String], label: String, background: Bool = false,
                         consumed: String? = nil, session: String? = nil) {
        guard ready, !busy else { return }
        issue = nil
        activeCommand = label
        // 两次递增分别隔开操作前、操作中、操作后的快照。第一次让旧目标的读取失效，
        // 第二次让仅包含中间进度的读取失效。只在开始时递增，结束后的刷新可能被合并掉。
        refreshSequence += 1
        let expectedScope = snapshot.scope
        operation = Task { [weak self] in
            guard let self else { return }
            var updated: ProjectCatalog?
            do {
                if LoopClient.returnsCatalog(arguments) {
                    updated = try await LoopClient.projects(arguments, scope: expectedScope, session: session)
                    if arguments.first == "project-add" { self.showRegistration = false }
                } else {
                    try await LoopClient.invoke(arguments, scope: expectedScope, session: session,
                                                timeout: arguments.first == "sync" ? 90 : 1800)
                }
                if arguments.first == "sync" { self.clearSyncFailure() }
                if let consumed { self.comments.removeValue(forKey: consumed) }
                if arguments.first == "configure" { self.showSetup = false }
            } catch is CancellationError {
                self.issue = "已请求停止。已完成的源码修改不会自动撤销。"
                self.disarm()
            } catch {
                if background && arguments.first == "sync" {
                    self.retryDelay = min(60, max(8, self.retryDelay * 2))
                    self.syncIssue = "设备同步暂时中断，将自动重试。\(error.localizedDescription)"
                } else {
                    self.issue = error.localizedDescription
                }
                self.disarm()
            }
            self.refreshSequence += 1
            await self.refresh()
            if let updated { self.applyCatalog(updated) }
            else if !background { self.nextCatalog = .distantPast }
            self.operation = nil
            self.activeCommand = nil
            let regularDelay: TimeInterval = background && self.snapshot.platform == "device" ? 8 : 4
            self.nextSync = Date().addingTimeInterval(max(regularDelay, self.retryDelay))
        }
    }
}
