#if DEBUG && LOOPLAB_OBSERVATIONS
import UIKit
import UIKit.UIGestureRecognizerSubclass
import OSLog

/// 一张冻结画面只携带值类型，不持有宿主窗口、触摸或输入控件。
struct LoopObservation {
    let frozen: Date
    let trail: [LLObservations.Event]
    let keyboard: [Int]?

    func report(hierarchy: [String]) -> LLObservations {
        LLObservations(trail: trail, logs: recentEvents(), keyboard: keyboard, hierarchy: hierarchy)
    }

    private func recentEvents() -> [LLObservations.Event] {
        // 仅查询本进程、本应用的固定分类。任意正文（包括带前缀的用户内容）都不能输出。
        guard let bundle = Bundle.main.bundleIdentifier else { return [] }
        #if LOOPLAB_TARGET_SCOPE
        let rules = LoopBuild.eventRules
        #else
        let rules = ["reading": ["library_open", "detail_open", "editor_focus"]]
        #endif
        guard !rules.isEmpty else { return [] }
        do {
            let store = try OSLogStore(scope: .currentProcessIdentifier)
            let start = store.position(date: frozen.addingTimeInterval(-30))
            let rule = NSPredicate(format: "subsystem == %@", bundle)
            let sequence = try store.getEntries(at: start, matching: rule)
            var events = [LLObservations.Event]()
            for entry in sequence.prefix(200) {
                guard let message = entry as? OSLogEntryLog, message.subsystem == bundle,
                      let accepted = rules[message.category] else { continue }
                let age = frozen.timeIntervalSince(message.date)
                guard (0...30).contains(age), accepted.contains(message.composedMessage) else { continue }
                if events.count == 12 { events.removeFirst() }
                events.append(.init(kind: message.composedMessage, secondsAgo: Int(age)))
            }
            return events
        } catch {
            // 日志属于辅助证据。系统限制、版本差异或日志尚未落盘都不应阻止标注。
            return []
        }
    }
}

/// 每个业务窗口一个只观察的手势识别器。永远不进入识别成功状态，不阻塞点击与滚动。
@MainActor
final class LoopTrail: UIGestureRecognizer {
    private var events: [(TimeInterval, String)] = []
    private var kind: String?
    private var scrollable = false

    func attach(to window: UIWindow?) {
        guard view !== window else { return }
        view?.removeGestureRecognizer(self)
        events.removeAll()
        cancelsTouchesInView = false
        delaysTouchesBegan = false
        delaysTouchesEnded = false
        window?.addGestureRecognizer(self)
    }

    override func canPrevent(_ other: UIGestureRecognizer) -> Bool { false }
    override func canBePrevented(by other: UIGestureRecognizer) -> Bool { false }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
        guard touches.count == 1, kind == nil, let target = touches.first?.view, target.window === view else {
            state = .failed
            return
        }
        var node: UIView? = target
        kind = "tap"
        // 不采集任何坐标、手势路径、视图标识或键值。遇到编辑区域时整次丢弃。
        while let current = node {
            if current is UITextField || current is UITextView || current.accessibilityIdentifier?.hasSuffix(".redact") == true {
                kind = nil
                state = .failed
                return
            }
            if current is UIControl { kind = "control" }
            if current is UIScrollView { scrollable = true }
            node = current.superview
        }
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent) {
        if kind != nil { kind = scrollable ? "scrollGesture" : "drag" }
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) {
        if let kind {
            let now = ProcessInfo.processInfo.systemUptime
            events.removeAll { now - $0.0 > 60 }
            if events.count >= 20 { events.removeFirst() }
            events.append((now, kind))
        }
        state = .failed
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) { state = .failed }
    override func reset() {
        super.reset()
        kind = nil
        scrollable = false
    }

    func freeze(in window: UIWindow) -> LoopObservation {
        let now = ProcessInfo.processInfo.systemUptime
        let trail: [LLObservations.Event] = view === window ? events.compactMap { time, name in
            let age = now - time
            return (0...60).contains(age) ? .init(kind: name, secondsAgo: Int(age)) : nil
        } : []
        // 键盘布局指南在收起时仍可能包含安全区。只报告覆盖业务区域的几何，不访问键盘视图。
        let box = window.rootViewController?.viewIfLoaded ?? window
        let rect = box.convert(box.keyboardLayoutGuide.layoutFrame, to: window).intersection(window.bounds)
        var keyboard: [Int]?
        if !rect.isEmpty, rect.height > window.safeAreaInsets.bottom + 1 {
            let values = [rect.minX, rect.minY, rect.width, rect.height]
            if values.allSatisfy({ (0...32768).contains($0) }) { keyboard = values.map { Int($0.rounded()) } }
        }
        return LoopObservation(frozen: Date(), trail: trail, keyboard: keyboard)
    }

    static func ancestors(_ view: UIView) -> [String] {
        var node: UIView? = view
        var result = [String]()
        // 使用有限公开类型集合，避免内部类名、泛型参数或业务字符串泄露。
        while let current = node, result.count < 8 {
            switch current {
            case is UIWindow: result.append("UIWindow")
            case is UILabel: result.append("UILabel")
            case is UIButton: result.append("UIButton")
            case is UIStackView: result.append("UIStackView")
            case is UITableView: result.append("UITableView")
            case is UICollectionView: result.append("UICollectionView")
            case is UIScrollView: result.append("UIScrollView")
            case is UIControl: result.append("UIControl")
            case is UIImageView: result.append("UIImageView")
            default: result.append("UIView")
            }
            node = current.superview
        }
        return result.reversed()
    }
}
#endif
