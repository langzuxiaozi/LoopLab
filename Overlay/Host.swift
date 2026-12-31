#if DEBUG
import UIKit

/// 只在本次开发包链接的静态对象中存在。构造器可以在窗口尚未就绪时调用，
/// 实际挂载在主队列执行一次，并在新 Scene 进入前台时补齐。
@_cdecl("LoopLabStart")
public func loopLabStart() {
    // 组件跟随宿主最低部署版本编译。旧系统保留正常业务启动，不创建浮窗或启动同步。
    guard #available(iOS 17.0, *) else { return }
    DispatchQueue.main.async { LoopCoordinator.shared.start() }
}

@MainActor
private final class LoopCoordinator: NSObject {
    static let shared = LoopCoordinator()
    private var windows: [ObjectIdentifier: LoopWindow] = [:]
    private var observing = false

    func start() {
        guard !observing else { return }
        observing = true
        // 工具可能晚于首个 Scene 激活，也可能早于第二个窗口出现。
        // 先订阅后枚举可同时覆盖两种时序，重叠的事件由 attach 按 Scene 对象去重。
        NotificationCenter.default.addObserver(self, selector: #selector(activated(_:)),
                                               name: UIScene.didActivateNotification, object: nil)
        NotificationCenter.default.addObserver(self, selector: #selector(disconnected(_:)),
                                               name: UIScene.didDisconnectNotification, object: nil)
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes { attach(scene) }
    }

    @objc private func activated(_ note: Notification) {
        if let scene = note.object as? UIWindowScene { attach(scene) }
    }

    @objc private func disconnected(_ note: Notification) {
        guard let scene = note.object as? UIWindowScene else { return }
        let window = windows.removeValue(forKey: ObjectIdentifier(scene))
        window?.isHidden = true
        window?.rootViewController = nil
    }

    private func attach(_ scene: UIWindowScene) {
        guard scene.session.role == .windowApplication, windows[ObjectIdentifier(scene)] == nil else { return }
        let window = LoopWindow(windowScene: scene)
        window.windowLevel = .alert + 1
        window.backgroundColor = .clear
        let host = LoopHost()
        window.rootViewController = host
        windows[ObjectIdentifier(scene)] = window
        // 首次只显示，不抢宿主输入焦点。等应用窗口完成布局后才做截图。
        window.isHidden = false
        Task { await host.refresh(allowCapture: false) }
    }
}

@MainActor
private final class LoopWindow: UIWindow {
    override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? {
        let hit = super.hitTest(point, with: event)
        // 保存备注或送出意见时工具会短暂禁用交互。此时也要由根视图挡住手指，
        // 否则在“保存”上连续轻点可能触发冻结图后方的业务按钮。空闲时仍完全透传。
        if let host = rootViewController as? LoopHost, hit === host.view || hit === self {
            return host.showingTool ? host.view : nil
        }
        return hit
    }
}

@MainActor
private final class LoopHost: UIViewController {
    #if LOOPLAB_OBSERVATIONS
    private let trail = LoopTrail(target: nil, action: nil)
    #endif
    private weak var previousKey: UIWindow?
    private weak var rail: UIView?
    private var railWasDragged = false
    private weak var editor: LoopEditor?
    private weak var inbox: LoopInbox?
    private weak var badge: UILabel?
    private weak var toast: UIView?
    private var timer: Timer?
    private var records: [LoopRecord] = []
    private var refreshing = false
    private var refreshFailed = false
    private let opened = ProcessInfo.processInfo.systemUptime
    private var restoreAttempts = 0
    private let navigation = LoopNavigation()
    var showingTool: Bool { editor != nil || inbox != nil }

    private var hostWindow: UIWindow? {
        let candidates = view.window?.windowScene?.windows.filter {
            !($0 is LoopWindow) && $0.windowLevel == .normal && !$0.isHidden && $0.alpha > 0 && $0.rootViewController != nil
        } ?? []
        // 弹窗和场景切换可能更换业务窗口。旧窗口已经隐藏时不可继续对它截图；
        // 多个窗口同时存在且无法确认焦点时也不凭数组顺序猜测。
        if let key = candidates.first(where: \.isKeyWindow) { return key }
        if let previousKey, candidates.contains(where: { $0 === previousKey }) { return previousKey }
        return candidates.count == 1 ? candidates.first : nil
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .clear
        let open = LoopUI.button("open", "添加标注", symbol: "square.and.pencil", iconOnly: true) { [weak self] in self?.annotate() }
        let items = LoopUI.button("inbox", "我的标注", symbol: "tray", iconOnly: true) { [weak self] in self?.openInbox() }
        open.configuration?.baseForegroundColor = LoopUI.accent
        let pair = LoopUI.stack([open, items], gap: 0)
        pair.distribution = .fillEqually
        let rail = LoopUI.card(pair, radius: 18, inset: 0)
        self.rail = rail
        view.addSubview(rail)
        // 整张卡片按手指增量移动。轻点保留两个按钮的原有行为，起拖后取消按钮触摸。
        let pan = UIPanGestureRecognizer(target: self, action: #selector(dragRail(_:)))
        pan.maximumNumberOfTouches = 1
        pan.cancelsTouchesInView = true
        rail.addGestureRecognizer(pan)
        let badge = LoopUI.label("", size: 11, weight: .bold, color: .white)
        self.badge = badge
        badge.textAlignment = .center
        badge.layer.cornerRadius = 9
        badge.layer.masksToBounds = true
        badge.isUserInteractionEnabled = false
        badge.backgroundColor = LoopUI.accent
        badge.isHidden = true
        badge.translatesAutoresizingMaskIntoConstraints = false
        rail.addSubview(badge)
        NSLayoutConstraint.activate([
            badge.widthAnchor.constraint(equalToConstant: 18),
            badge.heightAnchor.constraint(equalToConstant: 18),
            badge.centerXAnchor.constraint(equalTo: rail.leadingAnchor, constant: 2),
            badge.centerYAnchor.constraint(equalTo: rail.centerYAnchor, constant: 6)
        ])
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in await self?.refresh(allowCapture: true) }
        }
    }

    override func viewDidDisappear(_ animated: Bool) {
        super.viewDidDisappear(animated)
        timer?.invalidate()
        timer = nil
    }

    deinit { timer?.invalidate() }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        positionRail(by: .zero)
        // 旋转后屏幕比例变化，旧笔迹不能被当作新窗口坐标。
        if let editor, abs(editor.capture.image.size.width - view.bounds.width) > 1 ||
            abs(editor.capture.image.size.height - view.bounds.height) > 1 {
            dismissTool()
            show("窗口尺寸已变，请重新标注")
        }
    }

    @objc private func dragRail(_ pan: UIPanGestureRecognizer) {
        guard pan.state == .began || pan.state == .changed || pan.state == .ended else { return }
        let delta = pan.translation(in: view)
        pan.setTranslation(.zero, in: view)
        guard delta.x.isFinite, delta.y.isFinite else { return }
        railWasDragged = true
        positionRail(by: delta)
    }

    private func positionRail(by delta: CGPoint) {
        let area = view.safeAreaLayoutGuide.layoutFrame
        guard let rail, !area.isEmpty else { return }
        let initial = CGRect(x: area.maxX - 44, y: area.midY - 46, width: 42, height: 92)
        let source = railWasDragged ? rail.frame : initial
        rail.frame = LoopUI.moved(source, by: delta, within: area)
    }

    func refresh(allowCapture: Bool) async {
        // 主线程上的任务也会在 await 时让出执行权。若磁盘读取慢于轮询周期，
        // 让下一次定时器跳过本轮，避免两次刷新交错执行页面恢复。
        guard !refreshing, let window = view.window, !window.isHidden else { return }
        if allowCapture && window.windowScene?.activationState != .foregroundActive { return }
        if LoopLaunch.viewport != nil {
            if showingTool || ProcessInfo.processInfo.systemUptime - opened >= 38 {
                navigation.stop()
            } else if let hostWindow {
                navigation.watch(hostWindow)
            }
        }
        #if LOOPLAB_OBSERVATIONS
        if !showingTool { trail.attach(to: hostWindow) }
        #endif
        refreshing = true
        defer { refreshing = false }
        do {
            records = try await LoopStore.shared.all()
            refreshFailed = false
            inbox?.update(records)
            let count = records.filter { ["review", "answered", "draft", "failed"].contains($0.state) }.count
            badge?.isHidden = count == 0
            badge?.text = count > 9 ? "9+" : "\(count)"
            // 绝大多数轮询只有小型 JSON 读取。仅有本次安装已回执的待验收请求才尝试复拍。
            // 等待存储 actor 时用户可能刚打开编辑器，因此 await 前后都要检查 editor。
            if allowCapture, editor == nil, await LoopStore.shared.needsCapture(records), editor == nil, inbox?.isPreviewing != true,
               let hostWindow {
                // 仅处理启动时指定的本地票据和当前安装。分页重启有独立进程，未请求的页面不抢焦点。
                // 限制在启动初期，用户已经打开工具或开始自行操作时不持续拉回滚动位置。
                if !showingTool, restoreAttempts < 3, ProcessInfo.processInfo.systemUptime - opened < 38,
                   let uid = LoopLaunch.viewport,
                   let row = records.first(where: { $0.ticket.id == uid && $0.state == "waiting" }),
                   row.round?.installID == LoopBuild.id, let position = row.ticket.viewport {
                    if let stack = position.stack, navigation.advance(stack, in: hostWindow) { return }
                    restoreAttempts += 1
                    if LoopPosition.restore(position, in: hostWindow) { return }
                }
                guard let capture = LoopCapture.capture(hostWindow) else { return }
                if try await LoopStore.shared.saveAfter(capture, for: records, restoredLayers: navigation.restoredLayers) {
                    show("已采集新版本，等待同步")
                }
            }
        } catch {
            // 连续离线或空间不足时只提示一次，轮询仍会重试未发布的清单。
            if !allowCapture || !refreshFailed { show("收件箱读写失败，请检查存储空间。稍后会重试同步。") }
            refreshFailed = true
        }
    }

    private func show(_ message: String) {
        toast?.removeFromSuperview()
        let label = LoopUI.label(message, size: 14, weight: .medium)
        let card = LoopUI.card(label, radius: 18, inset: 12)
        toast = card
        card.isUserInteractionEnabled = false
        card.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(card)
        NSLayoutConstraint.activate([
            card.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            card.widthAnchor.constraint(lessThanOrEqualTo: view.widthAnchor, constant: -36),
            card.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 10)
        ])
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak card] in card?.removeFromSuperview() }
    }

    private func enter(_ tool: UIView) {
        navigation.stop()
        previousKey = hostWindow
        rail?.isHidden = true
        view.loopPin(tool)
        view.window?.makeKey()
    }

    private func dismissTool() {
        view.endEditing(true)
        editor?.removeFromSuperview()
        inbox?.removeFromSuperview()
        editor = nil
        inbox = nil
        rail?.isHidden = false
        if let prior = previousKey, !prior.isHidden, prior.windowScene === view.window?.windowScene {
            prior.makeKey()
        }
        previousKey = nil
        Task { await refresh(allowCapture: false) }
    }

    private func annotate() {
        guard let hostWindow, let frozen = LoopCapture.capture(hostWindow) else {
            show("画面尚未就绪，请稍后重试")
            return
        }
        #if LOOPLAB_OBSERVATIONS
        // 在标注窗口获得输入焦点之前冻结，避免把备注输入和标注操作混进业务现场。
        var capture = frozen
        capture.observation = trail.freeze(in: hostWindow)
        #else
        let capture = frozen
        #endif
        let tool = LoopEditor(capture: capture)
        editor = tool
        tool.close = { [weak self] in self?.dismissTool() }
        tool.saved = { [weak self, weak tool] result in
            // 旋转导致旧编辑器关闭时，异步编码完成的回调不能关闭刚刚打开的新工具。
            guard let self, let tool, self.editor === tool else { return }
            self.dismissTool()
            // 手机只能确认已写入发送清单。是否已经同步、领取要以收件箱里的 Mac 回执为准。
            switch result {
            case .draft: self.show("草稿已保存 · 可在收件箱批量发送")
            case .submitted: self.show("已提交当前标注 · 等待 Mac 同步")
            case .sendFailed: self.show("发送失败 · 已保留草稿，请在收件箱重试")
            }
        }
        tool.failure = { [weak self] message in self?.show(message) }
        enter(tool)
    }

    private func openInbox() {
        let tool = LoopInbox()
        inbox = tool
        // 预览冻结的是收件箱下方的业务窗口。不能把工具自身或后台场景当作复拍内容。
        tool.recapture = { [weak self, weak tool] in
            guard let self, let tool, self.inbox === tool, let window = self.hostWindow,
                  window.windowScene?.activationState == .foregroundActive else { return nil }
            return LoopCapture.capture(window)
        }
        tool.close = { [weak self] in self?.dismissTool() }
        tool.notify = { [weak self] message in self?.show(message) }
        enter(tool)
        tool.update(records)
        Task { await refresh(allowCapture: true) }
    }
}
#endif
