#if DEBUG
import UIKit

/// 统一控件视觉、无障碍名称与测试定位。SF Symbols 只作为图标，不依赖业务 App 的资源。
@MainActor
enum LoopUI {
    static let accent = UIColor(red: 0.97, green: 0.23, blue: 0.18, alpha: 1)

    /// 所有拖动使用父视图坐标和增量位移。安全区缩小时先限制尺寸再限制原点，
    /// 因而贴到边缘后反向移动可立即生效，无需先走完越过边界的距离。
    static func moved(_ frame: CGRect, by delta: CGPoint, within area: CGRect) -> CGRect {
        let width = min(frame.width, area.width), height = min(frame.height, area.height)
        let x = min(max(area.minX, frame.minX + delta.x), area.maxX - width)
        let y = min(max(area.minY, frame.minY + delta.y), area.maxY - height)
        return CGRect(x: x, y: y, width: width, height: height)
    }
    static func label(_ value: String, size: CGFloat = 15, weight: UIFont.Weight = .regular,
                      color: UIColor = .label, lines: Int = 0) -> UILabel {
        let label = UILabel()
        label.text = value
        label.textColor = color
        label.numberOfLines = lines
        label.font = UIFont.systemFont(ofSize: size, weight: weight)
        return label
    }

    static func button(_ id: String, _ title: String, symbol: String? = nil, iconOnly: Bool = false,
                       primary: Bool = false, action: @escaping () -> Void) -> UIButton {
        let button = UIButton(type: .system)
        button.accessibilityIdentifier = "loop." + id
        button.accessibilityLabel = title
        var config = UIButton.Configuration.plain()
        config.title = iconOnly ? nil : title
        config.image = symbol.flatMap { UIImage(systemName: $0) }
        config.imagePadding = 6
        config.contentInsets = NSDirectionalEdgeInsets(top: 7, leading: 9, bottom: 7, trailing: 9)
        config.titleTextAttributesTransformer = UIConfigurationTextAttributesTransformer { attributes in
            var attrs = attributes
            attrs.font = UIFont.systemFont(ofSize: 15, weight: .semibold)
            return attrs
        }
        button.configuration = config
        style(button, active: primary)
        button.addAction(UIAction { _ in action() }, for: .touchUpInside)
        return button
    }

    static func style(_ button: UIButton, active: Bool) {
        var config = button.configuration
        config?.baseForegroundColor = active ? .systemBackground : .label
        config?.background.backgroundColor = active ? .label : .clear
        config?.background.cornerRadius = 15
        button.configuration = config
    }

    static func stack(_ items: [UIView], row: Bool = false, gap: CGFloat = 10) -> UIStackView {
        let view = UIStackView(arrangedSubviews: items)
        view.axis = row ? .horizontal : .vertical
        view.spacing = gap
        return view
    }

    static func card(_ content: UIView, radius: CGFloat = 23, inset: CGFloat = 14) -> UIView {
        let view = UIView()
        view.layer.shadowColor = UIColor.black.cgColor
        view.layer.shadowOffset = CGSize(width: 0, height: 5)
        view.layer.shadowOpacity = 0.15
        view.layer.shadowRadius = 15
        let effect = UIVisualEffectView(effect: UIBlurEffect(style: .systemThickMaterial))
        effect.layer.cornerCurve = .continuous
        effect.layer.cornerRadius = radius
        effect.clipsToBounds = true
        view.loopPin(effect)
        effect.contentView.loopPin(content, inset: inset)
        return view
    }
}

extension UIView {
    func loopPin(_ child: UIView, inset: CGFloat = 0) {
        child.translatesAutoresizingMaskIntoConstraints = false
        addSubview(child)
        NSLayoutConstraint.activate([
            child.leadingAnchor.constraint(equalTo: leadingAnchor, constant: inset),
            child.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -inset),
            child.topAnchor.constraint(equalTo: topAnchor, constant: inset),
            child.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -inset)
        ])
    }
}

/// 直接跟踪触摸，避免和宿主滚动手势竞争。画布单独作为 UI 测试可识别的输入区域。
@MainActor
private final class LoopCanvas: UIView {
    var freehand = false
    var mark: LoopMark? { didSet { shape.path = mark?.path } }
    var select: ((CGPoint) -> CGRect?)?
    var completed: ((LoopMark) -> Void)?
    private let shape = CAShapeLayer()

    init(image: UIImage) {
        super.init(frame: .zero)
        isAccessibilityElement = true
        accessibilityIdentifier = "loop.canvas"
        accessibilityLabel = "标注画布"
        accessibilityTraits = [.allowsDirectInteraction]
        let preview = UIImageView(image: image)
        preview.contentMode = .scaleToFill
        loopPin(preview)
        shape.strokeColor = LoopUI.accent.cgColor
        shape.lineWidth = 3
        shape.lineJoin = .round
        shape.lineCap = .round
        shape.fillColor = nil
        layer.addSublayer(shape)
    }
    required init?(coder: NSCoder) { nil }

    private func location(_ touches: Set<UITouch>) -> CGPoint? {
        guard let p = touches.first?.location(in: self), p.x.isFinite, p.y.isFinite else { return nil }
        return CGPoint(x: min(bounds.width, max(0, p.x)), y: min(bounds.height, max(0, p.y)))
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard let p = location(touches) else { return }
        mark = LoopMark(points: [p], freehand: freehand)
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard let point = location(touches), var mark else { return }
        if mark.freehand {
            // 限制单次手势的复杂度，微小抖动不重复取样。
            if let previous = mark.points.last, hypot(previous.x - point.x, previous.y - point.y) < 1 { return }
            if mark.points.count < 1024 { mark.points.append(point) }
        } else if let first = mark.points.first { mark.points = [first, point] }
        self.mark = mark
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) {
        touchesMoved(touches, with: event)
        // 矩形工具轻点才尝试命中。未识别的空白区域和退化成一条线的拖动都不创建备注。
        if let mark, !mark.freehand, mark.bounds.width < 5, mark.bounds.height < 5,
           let point = mark.points.first, let rect = select?(point) {
            self.mark = LoopMark(rect: rect)
        }
        guard let mark, mark.bounds.width >= 5, mark.bounds.height >= 5, max(mark.bounds.width, mark.bounds.height) >= 10 else {
            self.mark = nil
            return
        }
        completed?(mark)
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) { mark = nil }
}

private extension LoopMark {
    init(rect: CGRect) {
        self.init(points: [CGPoint(x: rect.minX, y: rect.minY), CGPoint(x: rect.maxX, y: rect.maxY)], freehand: false)
    }
}

/// 画布只负责绘制，独立的透明手柄负责已有矩形的移动与缩放。红框仍由画布中的唯一笔迹
/// 绘制，白色手柄、备注和按钮不会烘焙进截图。所有坐标均在静止的编辑器内计算。
@MainActor
private final class LoopSelection: UIView {
    var changed: ((CGRect, Bool) -> Void)?
    private var initial: CGRect = .zero
    private var previous: CGPoint = .zero
    private var corner: CGPoint?
    private let corners = [CGPoint(x: 0, y: 0), CGPoint(x: 1, y: 0),
                           CGPoint(x: 0, y: 1), CGPoint(x: 1, y: 1)]

    override init(frame: CGRect) {
        super.init(frame: frame)
        isExclusiveTouch = true
        isAccessibilityElement = true
        accessibilityIdentifier = "loop.selection"
        accessibilityLabel = "调整选区"
        accessibilityHint = "拖动中间移动，拖动角点缩放"
        accessibilityTraits = [.allowsDirectInteraction]
        for _ in corners {
            let handle = UIView(frame: CGRect(x: 0, y: 0, width: 10, height: 10))
            handle.isUserInteractionEnabled = false
            handle.backgroundColor = .white
            handle.layer.borderColor = LoopUI.accent.cgColor
            handle.layer.borderWidth = 2
            handle.layer.cornerRadius = 5
            addSubview(handle)
        }
    }
    required init?(coder: NSCoder) { nil }

    override func layoutSubviews() {
        super.layoutSubviews()
        for (corner, handle) in zip(corners, subviews) {
            handle.center = CGPoint(x: bounds.width * corner.x, y: bounds.height * corner.y)
        }
    }

    override func point(inside point: CGPoint, with event: UIEvent?) -> Bool {
        bounds.insetBy(dx: -12, dy: -12).contains(point)
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard let touch = touches.first, let parent = superview else { return }
        parent.endEditing(true)
        initial = frame
        previous = touch.location(in: parent)
        let p = touch.location(in: self)
        // 小选区中央仍需留出平移空间，角点的触控范围可以向外扩展。
        corner = corners.first {
            abs(p.x - bounds.width * $0.x) <= min(18, bounds.width / 3) &&
            abs(p.y - bounds.height * $0.y) <= min(18, bounds.height / 3)
        }
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard let parent = superview, let point = touches.first?.location(in: parent) else { return }
        let delta = CGPoint(x: point.x - previous.x, y: point.y - previous.y)
        guard delta.x.isFinite, delta.y.isFinite else { return }
        previous = point
        if let corner {
            // 对角点保持不动，避免经过对角点后选区翻转，或产生大小为零的裁图。
            let area = parent.bounds
            let w = min(12, initial.width), h = min(12, initial.height)
            let left = corner.x == 0 ? min(frame.maxX - w, max(area.minX, frame.minX + delta.x)) : frame.minX
            let right = corner.x == 1 ? max(frame.minX + w, min(area.maxX, frame.maxX + delta.x)) : frame.maxX
            let top = corner.y == 0 ? min(frame.maxY - h, max(area.minY, frame.minY + delta.y)) : frame.minY
            let bottom = corner.y == 1 ? max(frame.minY + h, min(area.maxY, frame.maxY + delta.y)) : frame.maxY
            frame = CGRect(x: left, y: top, width: right - left, height: bottom - top)
        } else {
            frame = LoopUI.moved(frame, by: delta, within: parent.bounds)
        }
        changed?(frame, false)
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) {
        touchesMoved(touches, with: event)
        changed?(frame, true)
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) {
        frame = initial
        changed?(frame, true)
    }
}

@MainActor
final class LoopEditor: UIView {
    var close: (() -> Void)?
    var saved: ((LoopStore.SaveResult) -> Void)?
    var failure: ((String) -> Void)?
    let capture: LoopCapture
    private let canvas: LoopCanvas
    private var noteCard: UIView?
    private var selection: LoopSelection?
    private var number = 1
    private var saving = false
    private lazy var rect = LoopUI.button("rect", "矩形", symbol: "rectangle", iconOnly: true, primary: true) { [weak self] in self?.setPen(false) }
    private lazy var pen = LoopUI.button("pen", "自由绘制", symbol: "scribble", iconOnly: true) { [weak self] in self?.setPen(true) }
    private var toolbarWasDragged = false
    private lazy var toolbar: UIView = {
        let end = LoopUI.button("close", "关闭", symbol: "xmark", iconOnly: true) { [weak self] in self?.close?() }
        let undo = LoopUI.button("undo", "撤销", symbol: "arrow.uturn.backward", iconOnly: true) { [weak self] in
            self?.reset()
        }
        let row = LoopUI.stack([end, pen, rect, undo], row: true, gap: 4)
        row.distribution = .fillEqually
        return LoopUI.card(row, radius: 26, inset: 6)
    }()

    init(capture: LoopCapture) {
        self.capture = capture
        self.canvas = LoopCanvas(image: capture.image)
        super.init(frame: .zero)
        loopPin(canvas)
        canvas.select = { [weak self] point in self?.hitElement(at: point) }
        canvas.completed = { [weak self] mark in self?.prompt(mark) }
        addSubview(toolbar)
        // 手势挂在整张卡片上，按钮和间隙都能起拖。识别为拖动后取消按钮触摸，轻点仍走原操作。
        let pan = UIPanGestureRecognizer(target: self, action: #selector(dragToolbar(_:)))
        pan.maximumNumberOfTouches = 1
        pan.cancelsTouchesInView = true
        toolbar.addGestureRecognizer(pan)
    }
    required init?(coder: NSCoder) { nil }

    override func layoutSubviews() {
        super.layoutSubviews()
        // 首次拖动前保持顶部居中，之后在旋转或安全区变化时只把越界的部分移回屏内。
        positionToolbar(by: .zero)
    }

    @objc private func dragToolbar(_ pan: UIPanGestureRecognizer) {
        guard pan.state == .began || pan.state == .changed || pan.state == .ended else { return }
        // 以编辑器为固定坐标系，每次只消费新增位移，贴边后反向移动也能立即跟手。
        let delta = pan.translation(in: self)
        pan.setTranslation(.zero, in: self)
        guard delta.x.isFinite, delta.y.isFinite else { return }
        toolbarWasDragged = true
        positionToolbar(by: delta)
    }

    private func positionToolbar(by delta: CGPoint) {
        let area = safeAreaLayoutGuide.layoutFrame
        guard !area.isEmpty else { return }
        let width = min(216, area.width)
        let height = min(54, area.height)
        let origin = toolbarWasDragged ? toolbar.frame.origin : CGPoint(x: area.midX - width / 2, y: area.minY + 6)
        // 只移动工具栏外框，保留内部按钮的自动布局，画布及已绘制标注的坐标不变。
        toolbar.frame = LoopUI.moved(CGRect(origin: origin, size: CGSize(width: width, height: height)),
                                    by: delta, within: area)
    }

    /// 从冻结且已脱敏的节点中选取，避免轻点时再次访问已滚动的业务层。
    /// 图标或标题有时会与外层按钮同时出现，优先选取能定位到源码的控件。
    private func hitElement(at point: CGPoint) -> CGRect? {
        let probe = CGRect(x: point.x - 8, y: point.y - 8, width: 16, height: 16)
        let matches = capture.ranked(around: probe).filter {
            let frame = $0.rect
            return frame.contains(point) && frame.width >= 5 && frame.height >= 5 &&
                frame.width * frame.height < bounds.width * bounds.height * 0.8
        }
        // 明确点中带行身份的文字或图标时保留子控件边界。点在留白处则继续
        // 命中原来的显式按钮，不能因为父行有标识就让行内所有点击都选中整个卡片。
        let best = matches.first(where: { $0.identifiedRowChild }) ??
            matches.first(where: { $0.site != nil && !$0.inferred }) ??
            matches.first(where: { $0.site != nil }) ??
            matches.first(where: { !$0.identifier.isEmpty }) ?? matches.first
        return best?.rect.intersection(bounds)
    }

    private func setPen(_ enabled: Bool) {
        guard !saving else { return }
        reset()
        canvas.freehand = enabled
        LoopUI.style(pen, active: enabled)
        LoopUI.style(rect, active: !enabled)
    }

    private func reset() {
        guard !saving else { return }
        endEditing(true)
        noteCard?.removeFromSuperview()
        noteCard = nil
        selection?.removeFromSuperview()
        selection = nil
        toolbar.isHidden = false
        canvas.mark = nil
        canvas.isUserInteractionEnabled = true
    }

    private func prompt(_ mark: LoopMark) {
        canvas.isUserInteractionEnabled = false
        // 备注有独立“放弃”入口，隐藏绘制工具以免挡住选区或误触丢失正在输入的文字。
        toolbar.isHidden = true
        let composer = LoopNote(number: number, depth: capture.viewport?.stack?.count)
        let card = LoopUI.card(composer)
        noteCard = card
        card.translatesAutoresizingMaskIntoConstraints = false
        addSubview(card)
        // 默认避开目标；键盘弹出时将较低优先级的位置约束让给键盘，确保保存入口始终可达。
        let top = card.topAnchor.constraint(equalTo: safeAreaLayoutGuide.topAnchor, constant: 10)
        let bottom = card.bottomAnchor.constraint(equalTo: safeAreaLayoutGuide.bottomAnchor, constant: -10)
        top.priority = .defaultHigh
        bottom.priority = .defaultHigh
        let width = card.widthAnchor.constraint(equalTo: widthAnchor, constant: -28)
        width.priority = .defaultHigh
        let keyboard = card.bottomAnchor.constraint(lessThanOrEqualTo: keyboardLayoutGuide.topAnchor, constant: -6)
        keyboard.priority = UILayoutPriority(990)
        NSLayoutConstraint.activate([
            width, keyboard, card.widthAnchor.constraint(lessThanOrEqualToConstant: 408),
            card.centerXAnchor.constraint(equalTo: centerXAnchor),
            card.topAnchor.constraint(greaterThanOrEqualTo: safeAreaLayoutGuide.topAnchor, constant: 4)
        ])
        // 仅在首次选取和每次调整结束后重新排序候选、让卡片避开目标。移动过程只更新几何，
        // 不反复创建备注控件，用户选择的模式和已输入的文字均保留。
        let updateMatch: (CGRect) -> Void = { [weak self, weak composer] rect in
            guard let self else { return }
            let visible = rect.intersection(CGRect(origin: .zero, size: self.capture.image.size))
            composer?.describe(self.capture.ranked(around: visible).first)
            top.isActive = visible.midY >= self.bounds.midY
            bottom.isActive = !top.isActive
        }
        updateMatch(mark.bounds)
        if !mark.freehand {
            let handles = LoopSelection(frame: mark.bounds)
            selection = handles
            insertSubview(handles, belowSubview: card)
            handles.changed = { [weak self] rect, ended in
                guard let self, !self.saving else { return }
                self.canvas.mark = LoopMark(rect: rect)
                if ended { updateMatch(rect) }
            }
        }
        composer.discard = { [weak self] in self?.reset() }
        composer.submit = { [weak self] note, kind, action in
            // 放手后的最终几何必须同时用于红框、局部截图、控件命中和存储坐标。
            guard let self, !self.saving, let finalMark = self.canvas.mark else { return }
            self.saving = true
            self.isUserInteractionEnabled = false
            self.endEditing(true)
            Task {
                defer { self.saving = false; self.isUserInteractionEnabled = true }
                do {
                    let result = try await LoopStore.shared.save(self.capture, mark: finalMark, note: note,
                                                                 kind: kind, sendNow: action == .send)
                    self.saving = false
                    self.reset()
                    self.number += 1
                    if action != .another { self.saved?(result) }
                } catch let error as LoopStore.Failure {
                    self.failure?(error.localizedDescription)
                } catch { self.failure?("保存失败，请检查存储空间后重试。") }
            }
        }
    }
}

@MainActor
private final class LoopNote: UIView {
    /// 选择标注类型不会触发保存或发送。继续标注与保存草稿都留在本机，只有发送才创建清单。
    enum Action { case another, draft, send }
    var discard: (() -> Void)?
    var submit: ((String, String, Action) -> Void)?
    private let mode = UISegmentedControl(items: ["修复", "提问"])
    private var kind: String { mode.selectedSegmentIndex == 1 ? "ask" : "fix" }
    private let text = UITextView()
    private let match = LoopUI.label("", size: 13, weight: .medium, color: .secondaryLabel, lines: 2)
    private let hint = LoopUI.label("", size: 13, color: .secondaryLabel)

    init(number: Int, depth: Int?) {
        super.init(frame: .zero)
        let route = depth.map { " · 已记录 \($0 - 1) 层导航" } ?? ""
        let title = LoopUI.label("●  \(number)   添加备注" + route, size: 16, weight: .semibold)
        title.textColor = LoopUI.accent
        match.accessibilityIdentifier = "loop.match"
        match.isAccessibilityElement = true
        mode.accessibilityIdentifier = "loop.mode"
        mode.accessibilityLabel = "标注类型"
        mode.selectedSegmentIndex = 0
        mode.addTarget(self, action: #selector(updateHint), for: .valueChanged)
        updateHint()
        text.backgroundColor = .tertiarySystemFill
        text.layer.cornerRadius = 13
        text.textContainerInset = UIEdgeInsets(top: 10, left: 8, bottom: 10, right: 8)
        text.font = .systemFont(ofSize: 16)
        text.accessibilityLabel = "问题说明"
        text.accessibilityIdentifier = "loop.note"
        let cancel = LoopUI.button("discard", "放弃") { [weak self] in self?.discard?() }
        let another = LoopUI.button("another", "＋ 继续") { [weak self] in self?.save(.another) }
        another.accessibilityHint = "保存当前草稿，继续在本页标注"
        let save = LoopUI.button("save", "保存草稿") { [weak self] in self?.save(.draft) }
        save.accessibilityHint = "稍后可在我的标注中勾选多条一起发送"
        let actions = LoopUI.stack([cancel, another, save], row: true, gap: 4)
        actions.distribution = .fillEqually
        let send = LoopUI.button("sendNow", "立即发送给 Codex", symbol: "paperplane.fill", primary: true) {
            [weak self] in self?.save(.send)
        }
        let scope = LoopUI.label("只发送当前标注，包含全屏截图", size: 12, color: .secondaryLabel)
        scope.textAlignment = .center
        send.accessibilityHint = scope.text

        // 常规尺寸下卡片随内容展开。横屏或键盘占用较多空间时允许滚动到下方的发送按钮，
        // 保留说明和点击区域的完整高度，避免把按钮压扁或藏到键盘下面。
        let scroll = UIScrollView()
        scroll.delaysContentTouches = false
        scroll.keyboardDismissMode = .interactive
        scroll.contentInsetAdjustmentBehavior = .never
        loopPin(scroll)
        let content = LoopUI.stack([title, match, mode, hint, text, actions, send, scope], gap: 7)
        scroll.loopPin(content)
        for label in [title, match, hint, scope] {
            label.setContentCompressionResistancePriority(.required, for: .vertical)
        }
        let fit = content.heightAnchor.constraint(equalTo: scroll.frameLayoutGuide.heightAnchor)
        fit.priority = UILayoutPriority(900)
        NSLayoutConstraint.activate([
            content.widthAnchor.constraint(equalTo: scroll.frameLayoutGuide.widthAnchor), fit,
            mode.heightAnchor.constraint(equalToConstant: 32),
            text.heightAnchor.constraint(equalToConstant: 68),
            actions.heightAnchor.constraint(equalToConstant: 44),
            send.heightAnchor.constraint(equalToConstant: 46)
        ])
    }
    required init?(coder: NSCoder) { nil }

    /// 不显示开发机目录。没有稳定源码映射时仅展示实际识别到的信息，不虚构定位结果。
    func describe(_ element: LoopCapture.Element?) {
        guard let element else {
            match.text = "未识别到控件，可直接描述选区"
            return
        }
        // 结构键是开发包的内部校验依据，手机只需展示构造词、歧义提示和原始文件行号。
        if element.ambiguous {
            match.text = LLElement.ambiguousHint
            return
        }
        let name = element.inferred || element.creationAnchor ? "" : (element.identifier.isEmpty ? element.label : element.identifier)
        let identifier = (name as NSString).lastPathComponent
        let source = element.location.map { ($0 as NSString).lastPathComponent } ?? ""
        let detail = [element.role, identifier].filter { !$0.isEmpty }.joined(separator: " · ")
        match.text = source.isEmpty ? detail : detail + "\n" + source
    }

    @objc private func updateHint() {
        hint.text = kind == "fix" ? "发送后修改代码并安装，完成后由你验收" : "仅回答当前问题，不修改代码"
        hint.textColor = .secondaryLabel
    }

    private func save(_ action: Action) {
        let note = (text.text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        // 按 Unicode 标量计数，和 Mac 解析 JSON 时的 Python 字符串长度保持一致。
        guard !note.isEmpty, note.unicodeScalars.count <= 1200 else {
            hint.text = "请填写 1 至 1200 字的问题说明"
            hint.textColor = LoopUI.accent
            text.becomeFirstResponder()
            return
        }
        submit?(note, kind, action)
    }
}
#endif
