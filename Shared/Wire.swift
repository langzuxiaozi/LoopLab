import Foundation

/// 这里列举跨进程传输的持久状态。手机上的 accepting、abandoning 等只是本地等待提示。
/// 保持报告的原始字符串，旧工作台看到未来版本的状态仍能打开其余条目。
enum LLTicketStage: String, CaseIterable {
    case draft, sent, working, stopping, stopped, withdrawn, building, waiting
    case review, answered, accepted, unverified, failed, unknown

    var inProgress: Bool { [.working, .stopping, .building, .waiting].contains(self) }
    var terminal: Bool { [.accepted, .unverified, .stopped, .withdrawn].contains(self) }
    var canReview: Bool { self == .review || self == .answered }
}

/// 仅保存已脱敏、与最终选区相交的语义元素。site 是不含路径的构建内索引键，
/// 具体文件和行列由 Mac 对照该安装的索引与本轮源码摘要自行确定。
struct LLElement: Codable {
    // 创建锚点和业务 ID 共用 identifier，甚至可以同名。新票据直接声明来源和歧义，
    // 只有旧票据才需要从中文展示文字还原。编译期的 site 本身不能证明实例唯一。
    enum Framework: String, Codable { case uikit, swiftui }
    enum IdentityKind: String, Codable { case business, inferred, creation, none }
    static let creationPrefix = "UIKit · 创建 · "
    static let repeatedUIKitRole = "UIKit · 重复实例"
    static let repeatedBusinessRole = "UIKit · 重复业务标识"
    static let repeatedSwiftUIRole = "SwiftUI · 重复实例"
    static let ambiguousHint = "此控件无法唯一复拍，请重圈有唯一标识的目标，或改为提问。"
    let identifier: String
    let label: String
    let role: String
    let rect: [Double]
    let site: String?
    var framework: Framework? = nil
    var identityKind: IdentityKind? = nil
    var ambiguous: Bool? = nil

    var isCreation: Bool {
        if let identityKind { return identityKind == .creation }
        return role.hasPrefix(Self.creationPrefix) || role == Self.repeatedUIKitRole
    }

    var isAmbiguous: Bool {
        ambiguous ?? [Self.repeatedSwiftUIRole, Self.repeatedUIKitRole, Self.repeatedBusinessRole].contains(role)
    }
}

/// 仅业务 App 写入。UUID 贯穿手机和 Mac，与目录、分支、显示顺序无关。
/// 所有时间使用 Unix 秒。绘制区域采用屏幕比例，避免混用 point 与像素。
struct LLTicket: Codable, Identifiable {
    let id: String
    let note: String
    let kind: String
    let created: Double
    var sent: Bool
    // 这个安装号与原图一起保存。改完重装后，新包编号写进 LLRound.installID。
    // 若用新编号覆盖这里，就会拿新包的源码索引解释旧图，退回时也无法复核原声明。
    let installID: String
    let screen: String
    let context: String
    let rect: [Double]
    // 兼容缺少元素元数据的旧票据，沿用图像匹配流程。
    var elements: [LLElement]? = nil
    var browse: String? = nil
    var viewport: LLViewport? = nil
    var observations: LLObservations? = nil
}

/// 所有时间都相对冻结画面，消息体只有固定的事件名、整数几何和控件类型。
/// 不传入诊断对象时，旧版 Codable 票据仍可直接往返。
struct LLObservations: Codable {
    struct Event: Codable {
        let kind: String
        let secondsAgo: Int
    }
    let trail: [Event]
    let logs: [Event]
    let keyboard: [Int]?
    let hierarchy: [String]

    var summary: String {
        let keys = keyboard.map { $0.map(String.init).joined(separator: ", ") } ?? "未遮挡"
        let tree = hierarchy.isEmpty ? "无可验证层级" : hierarchy.joined(separator: " › ")
        return ["操作  " + Self.timeline(trail), "日志  " + Self.timeline(logs),
                "键盘  " + keys, "层级  " + tree].joined(separator: "\n")
    }

    private static func timeline(_ events: [Event]) -> String {
        events.isEmpty ? "窗口内无记录" : events.map { "\($0.kind) (−\($0.secondsAgo)s)" }.joined(separator: " → ")
    }
}

/// 无业务路由时，仅记录唯一、可重新识别的页签与垂直滚动位置。
/// 数值以屏幕点取整，不持久化输入内容、访问令牌、视图对象或点击序列。
struct LLViewport: Codable, Equatable {
    var tab: String?
    var scroll: String?
    var offset: Int?
    var extent: Int?
    // 锚点来自列表行已有的稳定标识，仅传摘要。相对位置允许负值，表示首行部分被裁切。
    // 原绝对坐标仍随复拍回传，便于区分「行位置一致」与「滚动高度没变」。
    var anchor: String?
    var anchorY: Int?
    // 只含已验证的根控制器和依次展示的页面类型，不包含业务参数、对象或点击序列。
    var stack: [String]? = nil

    /// 旧票据仍按完整几何复核；新票据一旦指定了锚点，不能用相同的像素偏移替代行身份。
    /// 使用方向明确的方法，避免修改 Equatable 导致收件箱把两张不同的快照当成相同数据。
    func matches(_ actual: LLViewport?) -> Bool {
        // 调用方向是「圈选时保存的条件.matches(本次观察值)」。旧记录可以没有 stack，
        // 但若圈选时已知道导航路径，就不能用碰巧相同的滚动位置补偿本次路径缺失。
        guard let actual, tab == actual.tab, scroll == actual.scroll,
              stack == nil || stack == actual.stack else { return false }
        if let anchor {
            // 列表顶部插入一行后，整页偏移会变。同一条数据相对视口顶边的距离
            // 仍可保持不变。Mac 端 pages.same_viewport 也要按这个顺序核对。
            return anchorY != nil && anchor == actual.anchor && anchorY == actual.anchorY
        }
        return anchorY == nil && offset == actual.offset && extent == actual.extent
    }
}

/// 保留原始需求与后续退回意见。安装完成之前 installID 必须为空，
/// 只回答的轮次永远没有安装 ID，因此不能误触发复拍。
struct LLRound: Codable {
    let number: Int
    let request: String
    let reply: String
    let installID: String
    let result: String
    // 旧版独立处理没有批次号。批量处理后每次退回都会产生自己的新 sendID。
    var sendID: String? = nil
}

/// 由 Mac 单向发布的结果快照。传输中断时允许读取上一次完整版本。
struct LLReport: Codable, Identifiable {
    let id: String
    let state: String
    let message: String
    let rounds: [LLRound]
    // 旧报告没有这些字段，等同于版本 0 的普通记录。
    var deletedAt: Double? = nil
    var trashVersion: Int? = nil
    // 独立执行器的领取号每次重新生成。专用线程直接使用该批次的 sendID。
    var operationID: String? = nil
    var purgeSource: String? = nil
    var pending: String? = nil
    var sendID: String? = nil
    var sourceLocations: [LLSourceLocation]? = nil

    /// 刚退回而尚未领取时，旧轮记录只能显示在历史中。不要让旧批次的源码
    /// 位置和安装版本看起来像正在进行的新任务。
    var currentSend: String? {
        guard state != "withdrawn", state != "stopped" else { return nil }
        let last = rounds.last?.sendID
        // 例如刚退回第 1 轮时，sendID 和 last 都还指向首批。此时没有新批次可展示。
        // 等第 2 轮被另一批领取，sendID 先变，rounds 要到答复落盘才会多一项。
        let id = awaitingReply ? (sendID == last ? nil : sendID) : (rounds.last?.sendID ?? sendID)
        guard let id, UUID(uuidString: id) != nil else { return nil }
        return id
    }

    /// 只展示本轮领取时已冻结的主元素位置。相邻元素没有证明用户点中了它。
    var primaryLocations: [LLSourceLocation] {
        guard let id = currentSend, id == sendID else { return [] }
        return (sourceLocations ?? []).filter { $0.elementIndex == 0 && $0.line > 0 && $0.column > 0 }
    }

    /// 会话接单到提交回复之间，rounds.last 仍然属于上一轮。两端都应优先展示当前进度。
    var awaitingReply: Bool { state == "sent" || state == "working" || state == "stopping" }
    var displayNumber: Int? {
        let last = rounds.last?.number
        guard awaitingReply else { return last }
        let previous = last ?? 0
        return previous < Int.max ? previous + 1 : nil
    }

    /// 只有收到复拍图的修复才作为可选的对比版本。问答和等待本轮回执时不虚构截图。
    var capturedRounds: [LLRound] {
        rounds.filter { round in
            round.number > 0 && round.result == "fixed" && !round.installID.isEmpty &&
                !(round.number == rounds.last?.number && ["waiting", "building", "unverified"].contains(state))
        }
    }
}

/// 决策只对手机上正在看的轮次有效，不能重复执行到下一轮。
struct LLDecision: Codable {
    let id: String
    let number: Int
    let action: String
    let comment: String
    // 同一轮安装失败后可能换包。放弃复拍只对用户明确看到的那个安装有效。
    var installID: String? = nil
    static let abandonNotice = "只结束这条标注的本轮复拍，保留代码修改和历史，结果记为未验证。可重新圈选。"
}

/// 与 Mac 的位置解析结果保持一致。这里仅展示相对路径，绝不拼接或打开任意本地文件。
struct LLSourceLocation: Codable, Equatable {
    let file: String
    let line: Int
    let column: Int
    // elementIndex 从 0 开始，指回原票据 elements 数组。一个元素可以有多条候选，
    // 所以不能拿定位结果在数组中的序号反推它属于选框里的哪个控件。
    let elementIndex: Int
    // kind 表示把握程度，match 表示依据。列表里两个价格共用一条声明时，
    // 可同时得到 ambiguous 与 creation，意思是创建行已知，商品实例还无法区分。
    let kind: String
    let match: String

    var caption: String {
        let certainty = kind == "exact" ? "精确" : (kind == "ambiguous" ? "多处候选" : "候选")
        return "\(certainty) · \(file):\(line):\(column)"
    }
}

extension LLTicket {
    /// 使用实际浏览地址，不按具体 App 枚举页面。没有可读路由的老版本回退到控制器。
    var page: String {
        if let browse, !browse.isEmpty { return browse }
        if let viewport {
            // 通用页面的滚动位置也决定复拍所需的视口。两个偏移不同的目标
            // 不能在批次摘要中被误并为同一个可复拍的页面。
            var labels = [String]()
            if let tab = viewport.tab, !tab.isEmpty { labels.append("页签 " + tab) }
            if let scroll = viewport.scroll, !scroll.isEmpty {
                labels.append(scroll)
                if let anchor = viewport.anchor, let y = viewport.anchorY {
                    labels.append("锚点 \(anchor.prefix(8)) · \(y) pt")
                } else if let offset = viewport.offset { labels.append("\(offset) pt") }
            }
            if !labels.isEmpty { return labels.joined(separator: " · ") }
        }
        return screen.isEmpty ? "未知页面" : screen
    }

    var targetName: String? {
        guard let element = elements?.first else { return nil }
        let identifier = element.identifier
        // 无标识控件的内部键只供跨构建匹配。界面保留角色和重复实例提示，
        // 不将临时生成的哈希暴露给用户或误当作业务 ID。
        if element.isCreation || element.isAmbiguous {
            return element.role
        }
        if element.identityKind == .inferred || (element.identityKind == nil && identifier.hasPrefix("ll6.")) {
            if element.role != "SwiftUI", !element.role.isEmpty { return element.role }
            let kind = identifier.split(separator: ".").dropFirst().first
            return kind.map { "SwiftUI " + $0 } ?? "SwiftUI"
        }
        if !identifier.isEmpty { return identifier }
        if !element.label.isEmpty { return element.label }
        return nil
    }
}

/// 展示层按条目与当前轮次分组，不把同一次安装当作同一次验收。新一轮被领取后，
/// 旧批次仍保留原成员和转入下一轮的事实，不能让剩余单条变成“整批已接受”。
struct LLBatchProgress {
    let id: String
    private(set) var total = 0
    private(set) var accepted = 0
    private(set) var ready = 0
    private(set) var waiting = 0
    private(set) var unverified = 0
    private(set) var moved = 0
    private var pages = Set<String>()

    init(id: String, entries: [(LLTicket, LLReport?)]) {
        self.id = id
        for (ticket, report) in entries {
            guard let report, report.id == ticket.id else { continue }
            let active = report.currentSend == id
            guard active || report.rounds.contains(where: { $0.sendID == id }) else { continue }
            pages.insert(ticket.page)
            total += 1
            if !active { moved += 1; continue }
            let stage = LLTicketStage(rawValue: report.state) ?? .unknown
            if stage.canReview { ready += 1 }
            else if stage == .accepted { accepted += 1 }
            else if stage == .waiting { waiting += 1 }
            else if stage == .unverified { unverified += 1 }
        }
    }

    var title: String { "批次 \(id.prefix(6)) · \(pages.count) 页 · \(total) 条" }
    var detail: String {
        var parts = ["已接受 \(accepted)/\(total)"]
        if ready > 0 { parts.append("待确认 \(ready)") }
        if waiting > 0 { parts.append("待复拍 \(waiting)") }
        if unverified > 0 { parts.append("未验证 \(unverified)") }
        if moved > 0 { parts.append("已转下轮 \(moved)") }
        return parts.joined(separator: " · ")
    }
}

/// 每次进入收件箱时，在上限内沿用“一次发送现有草稿”。用户开始挑选之后，
/// 刷新只能移除失效的条目，禁止悄悄勾选后来同步到达的另一条草稿。
struct LLDraftSelection {
    static let limit = 8
    private(set) var selected = Set<String>()
    private var initialized = false

    mutating func refresh(_ ids: [String]) {
        if !initialized && !ids.isEmpty {
            initialized = true
            if ids.count <= Self.limit { selected = Set(ids) }
        }
        selected.formIntersection(ids)
    }

    mutating func toggle(_ id: String) {
        if selected.remove(id) == nil && selected.count < Self.limit { selected.insert(id) }
    }
}

/// 手机和 Mac 使用相同的版本条件，避免刷新前选中的旧记录误删新一轮任务。
struct LLTrashRequest: Codable {
    /// 旧版删除和恢复请求没有 action，继续使用原有的 restore 字段。
    enum Action: String, Codable {
        case withdraw, stop, resend
    }
    static let stopNotice = "本批未完成的标注将一起停止。已写入的代码不会回滚，停止后可逐条删除。"
    struct Entry: Codable, Hashable {
        let id, source, state: String
        let round, version: Int
        let runID: String?
        init(_ ticket: LLTicket, _ report: LLReport?, state: String) {
            id = ticket.id
            source = ticket.installID
            self.state = state
            round = report?.rounds.count ?? 0
            version = report?.trashVersion ?? 0
            runID = state == "working" ? (report?.operationID ?? report?.sendID) : nil
        }
        // 两端只按当前快照展示入口。真正写入时 Mac 还会核对版本、来源和批次归属。
        var editable: Bool { ["draft", "sent", "review", "answered", "accepted", "failed", "withdrawn", "stopped", "unverified"].contains(state) }
        func allows(_ action: Action?) -> Bool {
            switch action {
            case .withdraw: return state == "sent"
            case .resend: return state == "withdrawn" || state == "stopped"
            case .stop: return state == "working" && UUID(uuidString: runID ?? "") != nil
            case nil: return editable
            }
        }
    }
    let id: String
    let restore: Bool
    let entries: [Entry]
    let action: Action?
    init(restore: Bool, entries: [Entry], action: Action? = nil) {
        id = UUID().uuidString
        self.restore = restore
        self.entries = entries
        self.action = action
    }
}
