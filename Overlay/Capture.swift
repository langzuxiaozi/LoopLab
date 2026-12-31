#if DEBUG
import CryptoKit
import UIKit

/// 所有坐标均相对于冻结时的应用窗口。笔迹只保留当前一次，继续标注以不同 UUID 保存。
struct LoopMark {
    var points: [CGPoint]
    let freehand: Bool

    /// 框选以起终点为准，自由绘制取全部采样点的包围盒。
    var bounds: CGRect {
        guard let first = points.first, let last = points.last else { return .zero }
        if !freehand {
            return CGRect(x: first.x, y: first.y, width: last.x - first.x, height: last.y - first.y).standardized
        }
        var frame = CGRect(origin: first, size: .zero)
        for point in points.dropFirst() { frame = frame.union(CGRect(origin: point, size: .zero)) }
        return frame.insetBy(dx: -3, dy: -3)
    }

    var path: CGPath {
        guard freehand, let first = points.first else {
            return CGPath(roundedRect: bounds, cornerWidth: 6, cornerHeight: 6, transform: nil)
        }
        let path = CGMutablePath()
        path.move(to: first)
        path.addLines(between: Array(points.dropFirst()))
        return path
    }
}

struct LoopCapture {
    /// 编译时只知道行模板的声明，动态部分在窗口已布局且完成隐私遮罩后再绑定。
    /// 不将父行源码偏移、静态前后缀或辅助匹配状态写进手机票据。
    struct RowReference {
        let site: String
        let staticLength: Int
    }

    struct Element {
        let rect: CGRect
        var description: String
        var identifier: String
        let label: String
        var role: String
        var site: String?
        let location: String?

        /// 业务标识与临时结构键分开处理。后者只代表源码中的视图声明，
        /// 同一声明生成多个可见控件时不能证明用户选择的是哪个实例。
        let inferred: Bool
        var row: RowReference?
        var hierarchy: [String] = []
        var creationAnchor = false
        var ambiguous = false
        static let repeatedRole = LLElement.repeatedSwiftUIRole
        var identifiedRowChild: Bool { row != nil && !ambiguous }
        var framework: LLElement.Framework { location != nil || inferred ? .swiftui : .uikit }
        var identityKind: LLElement.IdentityKind {
            if creationAnchor { return .creation }
            if inferred { return .inferred }
            return identifier.isEmpty ? .none : .business
        }

        mutating func markAmbiguous() {
            ambiguous = true
            // 保留 site，方便对照源码声明。即使以后页面只剩一个同名控件，
            // 原始标注的 ambiguous 也会阻止把它认作当初选中的实例。
            if creationAnchor { role = LLElement.repeatedUIKitRole }
            else if framework == .swiftui { role = Self.repeatedRole }
            else { role = LLElement.repeatedBusinessRole }
            description = role
        }
    }

    let image: UIImage
    let screen: String
    let elements: [Element]
    let environment: String
    let browse: String?
    let viewport: LLViewport?
    #if LOOPLAB_OBSERVATIONS
    var observation: LoopObservation?
    #endif

    /// 只有语法证明归属、可见范围吻合、父行身份非空且唯一时才建立实例键。
    /// 按父行 site 建索引，子控件仅查询同一个模板的可见行，不全表两两比较。
    /// 同一行的多个文字、图标只计算一次摘要。摘要不会跨标注泄露新的原始业务字段。
    static func resolveRows(_ elements: inout [Element]) {
        var rows = [String: [Int]]()
        var counts = [String: Int]()
        // SwiftUI 的显式 ID 可能同时出现在透明定位背景和同一控件的无障碍节点上。
        // 仅将同一位置、无独立绑定的表示视为镜像。别处的同名 UILabel、带自己
        // site 的 UIView、两个独立的标记都必须参与计数，否则列表换序会误认实例。
        var markers = [String: CGRect]()
        for element in elements where element.location != nil && !element.inferred {
            markers[element.identifier] = element.rect
        }
        for i in elements.indices {
            let element = elements[i]
            guard !element.identifier.isEmpty, element.row == nil else { continue }
            if element.site == nil, let marker = markers[element.identifier],
               marker.contains(CGPoint(x: element.rect.midX, y: element.rect.midY)) { continue }
            counts[element.identifier, default: 0] += 1
            if let site = element.site, !element.inferred { rows[site, default: []].append(i) }
        }
        var keys = [Int: String]()
        for i in elements.indices {
            guard let ref = elements[i].row else { continue }
            let rect = elements[i].rect
            let center = CGPoint(x: rect.midX, y: rect.midY)
            var parent: Int?
            for index in rows[ref.site] ?? [] where elements[index].rect.contains(center) {
                // 重叠卡片的前后关系无法从平面位置确定。保留模板提示，绝不默认取第一张。
                if parent != nil { parent = nil; break }
                parent = index
            }
            // 例如 guide.place. 加空的地点 ID 仍是非空字符串。长度要严格超过静态部分，
            // 并与构建端用同一单位计数。组合字符的 Unicode 标量数可能大于 Swift 的字符数。
            guard let parent, counts[elements[parent].identifier] == 1,
                  elements[parent].identifier.unicodeScalars.count > ref.staticLength else {
                elements[i].markAmbiguous()
                continue
            }
            if keys[parent] == nil {
                let digest = SHA256.hash(data: Data(elements[parent].identifier.utf8))
                keys[parent] = digest.prefix(16).map { String(format: "%02x", $0) }.joined()
            }
            if let key = keys[parent] {
                // 前半段区分同一卡片的标题和说明，后半段区分不同地点的同一标题模板。
                // 列表倒序时位置会变，业务 ID 相同的地点仍能得到相同的后缀。
                elements[i].identifier += "." + key
                counts[elements[i].identifier, default: 0] += 1
            }
        }
        // 同一个显式 ID 也可能被多张卡片复用。统计整页而非选框中的前六名，
        // 防止复拍时恰好只剩一个可见实例，或通过相同标识的原生节点绕过歧义检查。
        for i in elements.indices where counts[elements[i].identifier, default: 0] > 1 {
            elements[i].markAmbiguous()
        }
    }

    /// 先过滤与圈选无关的大容器，只保留相交面积占比高的小控件。
    func ranked(around mark: CGRect) -> [Element] {
        let center = CGPoint(x: mark.midX, y: mark.midY)
        let scored = elements.compactMap { element -> (CGFloat, Element)? in
            let frame = element.rect
            let overlap = frame.intersection(mark)
            guard !overlap.isNull, !overlap.isEmpty else { return nil }
            // 宽松框选标题时，框底可能只擦过下一行。没有标题标记时，单靠相交面积排序
            // 仍会把下一行当成目标。轻点要求框心命中，框住小控件时也允许其中心落在框内。
            // 两种情况都不满足就不提供定位依据，避免提示、持久化和复拍各自认领不同元素。
            let containsCenter = frame.contains(center)
            guard containsCenter || mark.contains(CGPoint(x: frame.midX, y: frame.midY)) else { return nil }
            let intersection = overlap.width * overlap.height
            let union = frame.width * frame.height + mark.width * mark.height - intersection
            // 轻点时小而具体的子控件优先。框选时主要按交并比，标识符只作弱加权，
            // 不让整页大容器仅凭存在源码映射就挤掉真正命中的小按钮。
            let weight: CGFloat = element.inferred ? 1.4 :
                (element.site != nil ? 1.6 : (element.identifier.isEmpty ? 1 : 1.2))
            let focus: CGFloat = containsCenter ? 1 : 0.35
            return (intersection / max(1, union) * weight * focus, element)
        }
        return scored.sorted { $0.0 > $1.0 }.prefix(6).map(\.1)
    }

    func context(around mark: CGRect) -> String {
        let nearby = ranked(around: mark).map {
            "\($0.description) frame=\(NSCoder.string(for: $0.rect.integral))"
        }
        return environment + " • " + (nearby.isEmpty ? "未识别到独立元素，请结合圈选位置和截图判断。" : nearby.joined(separator: " | "))
    }

    func targets(around mark: CGRect) -> [LLElement]? {
        // rect 来自窗口，image.size 也以点计。若用 CGImage 的像素宽高做分母，
        // 复拍时按点还原选框就会向左上角缩小，偏差还会随截图降采样比例变化。
        let size = image.size
        let items = ranked(around: mark).map { e in
            LLElement(identifier: e.identifier, label: e.label, role: e.role,
                      rect: [e.rect.minX / size.width, e.rect.minY / size.height,
                             e.rect.width / size.width, e.rect.height / size.height], site: e.site,
                      framework: e.framework, identityKind: e.identityKind, ambiguous: e.ambiguous)
        }
        return items.isEmpty ? nil : items
    }

    /// 只读取宿主窗口，不合成工具窗口，避免把侧签、备注、历史截图再次写入业务截图。
    /// 以 fail closed 处理空画面、未完成布局及过大的视图树。临时截图在遮罩完成前不交给存储层。
    @MainActor
    static func capture(_ window: UIWindow) -> LoopCapture? {
        let bounds = window.bounds
        guard let scene = window.windowScene, scene.activationState == .foregroundActive,
              bounds.size.width.isFinite, bounds.size.height.isFinite, bounds.width > 1, bounds.height > 1,
              bounds.width <= 8192, bounds.height <= 8192, window.alpha > 0, !window.isHidden else { return nil }

        var masks = [CGRect]()
        var candidates = [Element]()
        // 虚拟节点可能分别由多个容器暴露，甚至反向指回祖先。按对象身份去重，
        // 既不递归调用也不让一棵异常的可访问性树无限占用主线程。
        // 保留全窗的隐私遮罩遍历，但弹窗存在时仅允许前景子树贡献定位信息。
        // 在导航切换、弹窗进出动画期间不采集过渡帧。
        var top = window.rootViewController
        var panels = 0
        while let next = top?.presentedViewController {
            guard panels < 16, !next.isBeingPresented, !next.isBeingDismissed else { return nil }
            panels += 1
            top = next
        }
        let modal = panels > 0 ? top?.viewIfLoaded : nil
        if panels > 0 && modal == nil { return nil }
        var pending: [(NSObject, CGRect, Bool)] = [(window, bounds, modal == nil)]
        var clip = bounds
        var foreground = true
        var seen: Set<ObjectIdentifier> = [ObjectIdentifier(window)]
        let limit = 4096
        var references = limit * 3
        func enqueue(_ child: NSObject) -> Bool {
            // 同一个对象多路引用也计入预算，避免少量对象组成密集引用图。
            guard references > 0 else { return false }
            references -= 1
            guard seen.insert(ObjectIdentifier(child)).inserted else { return true }
            guard seen.count <= limit else { return false }
            pending.append((child, clip, foreground))
            return true
        }
        // 用户键入的内容可能并未标记 textContentType，因此文本编辑器整体遮蔽。
        // 其他控件只采用可访问性名称与角色，从不读取 textField.text 或 accessibilityValue。
        func inspect(_ object: NSObject, rect: CGRect, id: String?, label: String?, mask: Bool,
                     site: String? = nil, location: String? = nil, inferred: Bool = false, creationAnchor: Bool = false) {
            guard rect.minX.isFinite, rect.minY.isFinite, rect.maxX.isFinite, rect.maxY.isFinite else { return }
            let visible = rect.intersection(clip)
            guard !visible.isNull, !visible.isEmpty else { return }
            let name = label ?? ""
            var identifier = id ?? ""
            var row: RowReference?
            // 只有工具生成的 LL6 标记才能携带内部引用，业务 ID 中的冒号按原样保留。
            // 解开内部元数据后再执行脱敏判断，避免把随机的十六进制 site 当作手机号。
            if inferred && identifier.contains(":") {
                let fields = identifier.split(separator: ":", omittingEmptySubsequences: false)
                guard fields.count == 3, fields[0].hasPrefix("ll6."), fields[1].utf8.count == 16,
                      fields[1].utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                      let n = Int(fields[2]), (3..<160).contains(n) else { return }
                identifier = String(fields[0])
                row = RowReference(site: String(fields[1]), staticLength: n)
            }
            let sensitiveText = [name, identifier].contains { value in
                !value.isEmpty && (value.contains("@") ||
                    value.range(of: #"(?:\d[ -]?){10,19}"#, options: .regularExpression) != nil)
            }
            if mask || identifier.hasSuffix(".redact") || sensitiveText {
                masks.append(visible.insetBy(dx: -2, dy: -2))
                return
            }
            guard foreground, !identifier.isEmpty || !name.isEmpty else { return }
            // 票据的标识上限是 160 个 Unicode 标量。截断后相同前缀的两条业务记录
            // 可能被视为同一条，宁可放弃标识，保留其非敏感标签作为候选。
            if identifier.unicodeScalars.prefix(161).count > 160 {
                guard !name.isEmpty, site == nil else { return }
                identifier = ""
            }
            var role = site != nil && location != nil ? "SwiftUI" :
                (object.accessibilityTraits.contains(.button) ? "按钮" : String(describing: type(of: object)))
            if inferred, let kind = identifier.split(separator: ".").dropFirst().first {
                role = row == nil ? "SwiftUI · \(kind)（无标识）" : "SwiftUI · \(kind)（动态行）"
            }
            if creationAnchor { role = LLElement.creationPrefix + role }
            let text = creationAnchor ? "\(role) label=\(name.prefix(80))" :
                "\(role) id=\(identifier.prefix(80)) label=\(name.prefix(80))"
            candidates.append(Element(rect: visible, description: text, identifier: identifier,
                                      label: String(name.unicodeScalars.prefix(120)), role: String(role.prefix(80)),
                                      site: site, location: location, inferred: inferred, row: row,
                                      creationAnchor: creationAnchor))
            #if LOOPLAB_OBSERVATIONS
            // 与遮罩后的候选共同参与排序，只输出最终第一命中的祖先链。
            if let view = object as? UIView {
                candidates[candidates.count - 1].hierarchy = LoopTrail.ancestors(view)
            }
            #endif
        }
        while let (node, inheritedClip, front) = pending.popLast() {
            clip = inheritedClip
            foreground = front
            if let view = node as? UIView {
                guard !view.isHidden, view.alpha > 0.01, view.window === window || view === window else { continue }
                // frame 属于父视图坐标系。将自身 bounds 一次换到窗口坐标，
                // 才能把嵌套滚动造成的位移、祖先的裁剪区和用户的笔迹放在一起比较。
                let rect = view.convert(view.bounds, to: window)
                if view === modal { foreground = true }
                if view.clipsToBounds || view is UIScrollView {
                    clip = clip.intersection(rect)
                    if clip.isEmpty || clip.isNull { continue }
                }
                // 仅解析编译时附在透明 UIView 的短标签。文件名只用于手机展示，
                // 它不进入源码查找流程。Mac 仅信任本地开发包的 site 索引。
                if let tag = view.layer.name, tag.hasPrefix("LL5|") || tag.hasPrefix("LL6|") {
                    let parts = tag.split(separator: "|", maxSplits: 3, omittingEmptySubsequences: false)
                    if parts.count == 4, parts[1].utf8.count == 16,
                       parts[1].utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) {
                        inspect(view, rect: rect, id: String(parts[3]), label: nil, mask: false,
                                site: String(parts[1]), location: String(parts[2].prefix(100)),
                                inferred: parts[0] == "LL6")
                        continue
                    }
                }
                let redacted = view is UITextField || view is UITextView
                // 只有独立无障碍元素才读取 label，避免父容器将敏感子节点拼接成一个标题。
                #if LOOPLAB_TARGET_SCOPE
                // loopLabCreation 只在业务 ID 为空时返回值。即使某个业务 ID 恰好以
                // llswift. 开头，也要根据真实关联记录决定角色，避免错误地要求手动复拍。
                let binding = redacted ? nil : loopLabSite(view)
                let creation = redacted ? nil : loopLabCreation(view)
                #else
                let binding: String? = nil
                let creation: (site: String, identifier: String)? = nil
                #endif
                inspect(view, rect: rect, id: creation?.identifier ?? view.accessibilityIdentifier,
                        label: redacted ? nil : (view as? UILabel)?.text ?? (view.isAccessibilityElement ? view.accessibilityLabel : nil),
                        mask: redacted, site: binding ?? creation?.site, creationAnchor: creation != nil)
                if redacted { continue }
                for child in view.subviews {
                    if !enqueue(child) { return nil }
                }
            } else {
                // SwiftUI 可使用自己的 NSObject 节点实现公开的无障碍协议，
                // 不要求它一定继承 UIAccessibilityElement。frame 来自屏幕坐标系。
                let frame = node.accessibilityFrame
                if !frame.isNull, !frame.isEmpty, frame.minX.isFinite, frame.minY.isFinite,
                   frame.maxX.isFinite, frame.maxY.isFinite {
                    let id = (node as? UIAccessibilityIdentification)?.accessibilityIdentifier
                    inspect(node, rect: window.convert(frame, from: scene.screen.coordinateSpace),
                            id: id, label: node.isAccessibilityElement ? node.accessibilityLabel : nil, mask: false)
                }
            }
            // UIKit 列表通过可见 subviews 读取。不要访问会按索引创建离屏单元格的接口。
            if node is UITableView || node is UICollectionView || node.isAccessibilityElement { continue }
            var children = node.accessibilityElements ?? []
            // 宿主入口的系统版本检查不会传递到这个独立函数。按 iOS 15 编译时，
            // 只在 iOS 17 起读取自动化节点，缺少节点时继续使用下方的按索引枚举。
            if children.isEmpty, #available(iOS 17.0, *) {
                children = node.automationElements ?? []
            }
            if !children.isEmpty {
                guard children.count <= limit else { return nil }
                for case let child as NSObject in children {
                    if !enqueue(child) { return nil }
                }
            } else {
                // UIAccessibilityContainer 允许容器仅实现按索引提供节点的接口。
                let n = node.accessibilityElementCount()
                guard n != NSNotFound, n > 0 else { continue }
                guard n <= limit else { return nil }
                for i in 0..<n {
                    if let child = node.accessibilityElement(at: i) as? NSObject, !enqueue(child) { return nil }
                }
            }
        }

        let format = UIGraphicsImageRendererFormat()
        format.preferredRange = .standard
        // 限制大屏设备峰值内存，四通道每帧最多约 16 MB。
        format.scale = min(scene.screen.scale, sqrt(4_000_000 / (bounds.width * bounds.height)))
        format.opaque = true
        var rendered = false
        let image = UIGraphicsImageRenderer(size: bounds.size, format: format).image { renderer in
            rendered = window.drawHierarchy(in: CGRect(origin: .zero, size: bounds.size), afterScreenUpdates: true)
            let ctx = renderer.cgContext
            ctx.setFillColor(UIColor(white: 0.14, alpha: 1).cgColor)
            for rect in masks { ctx.fill(rect) }
        }
        guard rendered, image.cgImage != nil else { return nil }
        // 二次过滤，防止被遮盖区域内的子视图名称仍出现在文字上下文中。
        var clean = candidates.filter { candidate in !masks.contains { $0.intersects(candidate.rect) } }
        resolveRows(&clean)
        let controller = top.map { String(describing: type(of: $0)) } ?? "window"
        let screen = "\(controller.prefix(120)) • \(Int(bounds.width))×\(Int(bounds.height))"
        let mode = window.traitCollection.userInterfaceStyle == .dark ? "深色" : "浅色"
        let device = UIDevice.current
        let environment = "\(device.model) \(device.systemName) \(device.systemVersion) • \(mode) • \(window.traitCollection.preferredContentSizeCategory.rawValue) • 遮罩 \(masks.count)"
        // 仅处理经本地配置明确许可的只读浏览状态；不枚举偏好，也不保存用户输入。
        let browse = LoopBuild.browseKey.flatMap { UserDefaults.standard.string(forKey: $0) }
            .flatMap { $0.range(of: #"\A[A-Za-z0-9._~-]{1,180}\z"#, options: .regularExpression) != nil ? $0 : nil }
        // 业务路由包含稳定的业务实体，优先于仅依赖几何的通用恢复。
        let viewport = browse == nil ? LoopPosition.observe(window) : nil
        return LoopCapture(image: image, screen: screen, elements: clean, environment: environment,
                           browse: browse, viewport: viewport)
    }

    /// 标注图与局部图都从已经遮罩的同一底图生成，不做第二次截屏。
    /// 图形路径用 point，CGImage 裁切用像素，转换时按底图实际 scale 计算并限制在画布内。
    func attachments(for mark: LoopMark) -> (base: Data, marked: Data, crop: Data)? {
        guard let base = image.pngData() else { return nil }
        let format = UIGraphicsImageRendererFormat()
        format.scale = image.scale
        format.opaque = true
        format.preferredRange = .standard
        let marked = UIGraphicsImageRenderer(size: image.size, format: format).image { context in
            image.draw(at: .zero)
            let ctx = context.cgContext
            ctx.setStrokeColor(UIColor(red: 0.97, green: 0.23, blue: 0.18, alpha: 1).cgColor)
            ctx.setLineWidth(3)
            ctx.setLineCap(.round)
            ctx.setLineJoin(.round)
            ctx.addPath(mark.path)
            ctx.strokePath()
        }
        let cropRect = mark.bounds.insetBy(dx: -18, dy: -18).intersection(CGRect(origin: .zero, size: image.size))
        let pixels = cropRect.applying(.init(scaleX: image.scale, y: image.scale)).integral
        guard !pixels.isEmpty, let cgCrop = marked.cgImage?.cropping(to: pixels),
              let crop = UIImage(cgImage: cgCrop).pngData(), let full = marked.pngData() else { return nil }
        return (base, full, crop)
    }

    /// 重启后相同的业务 ID 仍可能出现在多个列表和区域。只取实际命中原选区的控件，
    /// 验收证明也复用该结果，不能由视图遍历顺序决定同名控件的源码位置。
    func reidentified(_ ticket: LLTicket) -> Element? {
        guard let primary = ticket.elements?.first, !primary.identifier.isEmpty, ticket.rect.count == 4 else { return nil }
        guard !primary.isAmbiguous else { return nil }
        let r = ticket.rect
        let area = CGRect(x: r[0] * image.size.width, y: r[1] * image.size.height,
                          width: r[2] * image.size.width, height: r[3] * image.size.height)
        // 改一行注释也会改变文件摘要，重建后同一声明的 site 可能已经变化。
        // 因此比对标识与创建角色，原先有 site 的目标仍须提供新 site，
        // 由 Mac 用本轮安装的索引核实它与标识是否对应。
        return ranked(around: area).first {
            !$0.ambiguous && $0.identifier == primary.identifier &&
            $0.creationAnchor == primary.isCreation &&
            (primary.framework == nil || primary.framework == $0.framework) &&
            (primary.identityKind == nil || primary.identityKind == $0.identityKind) &&
            (primary.site == nil || $0.site != nil)
        }
    }

    /// 文字重排只改变目标底部及其下方的坐标。证明保留脱敏后的摘要与实测边界，
    /// 供 Mac 对照原票据独立核验，不把新的业务文案或整个视图树写入传输文件。
    struct Reflow: Codable {
        let role: String
        let labelHash: String
        let rect: [Double]
    }

    struct Assessment {
        var problem: String?
        var reflow: Reflow?
        var manualOnly = false
    }

    /// 没有行锚点时，仅在同一命名滚动容器的顶部考虑重排。不能把遍历到的第一个
    /// 同名标签当成目标，必须整屏唯一，容器也要是原选区和新画面都能识别的同一个。
    private func reflow(_ ticket: LLTicket, from old: LLViewport, to now: LLViewport) -> Reflow? {
        guard let scroll = old.scroll, !scroll.isEmpty, old.tab == now.tab, now.scroll == scroll,
              old.anchor == nil, now.anchor == nil, old.anchorY == nil, now.anchorY == nil,
              old.offset == 0, now.offset == 0, let before = old.extent, let after = now.extent,
              (1...10_000_000).contains(before), (1...10_000_000).contains(after), before != after,
              let source = ticket.elements, let target = source.first, target.role == "UILabel",
              target.identifier.isEmpty, target.site == nil, target.rect.count == 4,
              !target.label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              target.label.unicodeScalars.count < 120,
              source.filter({ $0.identifier == scroll }).count == 1,
              source.filter({ $0.role == target.role && $0.label == target.label }).count == 1 else { return nil }

        let labels = elements.filter { $0.role == target.role && $0.label == target.label }
        let containers = elements.filter { $0.identifier == scroll }
        guard labels.count == 1, let label = labels.first, label.site == nil, label.identifier.isEmpty,
              containers.count == 1, let container = containers.first,
              container.rect.contains(label.rect), container.role == source.first(where: { $0.identifier == scroll })?.role,
              label.rect.width > 0, label.rect.height > 0 else { return nil }
        let width = image.size.width, height = image.size.height
        let a = target.rect
        // 若只有这一段多换了一行，标签左上角和宽度应保持不变，增加的高度
        // 应能解释整个滚动范围的增量。再插入一张卡片通常就不满足最后一项了。
        guard width > 0, height > 0, a.allSatisfy({ (0...1).contains($0) }),
              abs(label.rect.minX - a[0] * width) <= 1, abs(label.rect.minY - a[1] * height) <= 1,
              abs(label.rect.width - a[2] * width) <= 1,
              abs(label.rect.height - a[3] * height - CGFloat(after - before)) <= 1 else { return nil }
        let hash = SHA256.hash(data: Data(label.label.utf8)).map { String(format: "%02x", $0) }.joined()
        return Reflow(role: label.role, labelHash: hash, rect: [
            label.rect.minX / width, label.rect.minY / height, label.rect.width / width, label.rect.height / height
        ])
    }

    func matches(before: UIImage, ticket: LLTicket) -> Bool {
        assess(before: before, ticket: ticket).problem == nil
    }

    /// 手动确认只能替代图像相似度判断。原有安装、页面、命名容器、目标及锚点校验均保留。
    func assess(before: UIImage, ticket: LLTicket) -> Assessment {
        guard ticket.screen == screen else { return Assessment(problem: "当前页面或屏幕尺寸不同，请回到原标注页。") }
        guard ticket.rect.count == 4, ticket.rect.allSatisfy({ (0...1).contains($0) }) else {
            return Assessment(problem: "原选区无效，无法复拍。")
        }
        if let saved = ticket.browse, saved != browse { return Assessment(problem: "浏览地址不同，请打开原来的详情或弹窗。") }
        var layout: Reflow?
        if let saved = ticket.viewport, !saved.matches(viewport) {
            guard let current = viewport else { return Assessment(problem: "未找到唯一滚动区域，请关闭弹窗并等滚动停稳。") }
            if let stack = saved.stack, current.stack != stack {
                return Assessment(problem: "导航路径不同，正在等待原标注的详情页。")
            }
            guard saved.tab == current.tab, saved.scroll == current.scroll else {
                return Assessment(problem: "页签或滚动区域不同，请切回原页签。")
            }
            if saved.anchor != nil { return Assessment(problem: "列表锚点不一致，请让原来那一行回到原位置。") }
            guard let offset = saved.offset, current.offset == offset else {
                return Assessment(problem: saved.offset == 0 ? "请将标注页滚动到最顶部。" : "滚动位置不同，请将标注内容移回原处。")
            }
            layout = reflow(ticket, from: saved, to: current)
            guard layout != nil else {
                return Assessment(problem: "滚动范围由 \(saved.extent ?? 0) 变为 \(current.extent ?? 0) 点，无法唯一核对原文字及位置。")
            }
        }
        if ticket.elements?.first?.isAmbiguous == true {
            return Assessment(problem: "原标注含重复实例。请放弃本轮复拍后重新圈选。")
        }
        if let primary = ticket.elements?.first, !primary.identifier.isEmpty, reidentified(ticket) == nil {
            return Assessment(problem: "没有在原选区找到相同的控件或列表实例。")
        }
        // 创建键仅证明声明，不证明动态行或页面生命周期身份。实验版要求本人明确确认复拍。
        if let primary = ticket.elements?.first, primary.isCreation {
            guard primary.site != nil else { return Assessment(problem: "原创建标记缺失，请重新圈选。") }
            return Assessment(problem: "UIKit 创建标记只证明控件声明，请核对是否为原来的实例后手动确认复拍。",
                              reflow: layout, manualOnly: true)
        }
        let w = 48, h = 80
        // 对齐变化前后的段落底部。只平移下方的采样网格，不拉伸原图，也不改动实际保存的 PNG。
        // 对齐后的计算量仍是固定的 48 × 80。变化量取自标签实际高度而非整个页面的估算高度。
        let original = ticket.elements?.first?.rect
        var cut = 1.0, shift = 0.0
        if let layout, let r = original {
            cut = r[1] + r[3]
            shift = layout.rect[1] + layout.rect[3] - cut
        }
        // 先在原图像素空间截出两张图共有的下半部分，再缩到同样多的整数行。
        // 如果先缩到 80 行再平移，19 点只剩约 1.6 行，绘制取整会错开高对比细线。
        let firstRow = Int(ceil(cut * Double(h)))
        let endRow = Int(floor((1 - max(0, shift)) * Double(h)))
        func sample(_ image: UIImage, translate: Double) -> [UInt8]? {
            guard let source = image.cgImage else { return nil }
            var bytes = [UInt8](repeating: 0, count: w * h)
            let success = bytes.withUnsafeMutableBytes { raw -> Bool in
                guard let ctx = CGContext(data: raw.baseAddress, width: w, height: h, bitsPerComponent: 8,
                                          bytesPerRow: w, space: CGColorSpaceCreateDeviceGray(),
                                          bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
                ctx.interpolationQuality = .high
                let bounds = CGRect(x: 0, y: 0, width: w, height: h)
                ctx.draw(source, in: bounds)
                if shift != 0, firstRow < endRow {
                    let height = Double(source.height)
                    let top = ((Double(firstRow) / Double(h) + translate) * height).rounded()
                    let bottom = ((Double(endRow) / Double(h) + translate) * height).rounded()
                    guard top >= 0, bottom <= height, bottom > top,
                          let part = source.cropping(to: CGRect(x: 0, y: top, width: Double(source.width), height: bottom - top))
                    else { return false }
                    ctx.draw(part, in: CGRect(x: 0, y: h - endRow, width: w, height: endRow - firstRow))
                }
                return true
            }
            return success ? bytes : nil
        }
        guard let old = sample(before, translate: 0), let now = sample(image, translate: shift) else {
            return Assessment(problem: "读取画面失败，请重试复拍。")
        }
        let r = ticket.rect
        // 标题改色或换文案后，最应该变化的正是选区。略微外扩再排除，
        // 只用周围内容判断是否回到原页面，修改效果留给用户对照原图验收。
        let blocked = CGRect(x: r[0], y: r[1], width: r[2], height: r[3]).insetBy(dx: -0.015, dy: -0.015)
        var similar = 0, compared = 0, edges = 0, matchingEdges = 0
        for y in 1..<h {
            // 新页面更长时，旧画面最下方的一小部分已超出屏幕，不能当成错页。
            if y >= endRow { continue }
            let row = Double(y) / Double(h)
            for x in 1..<w {
                if blocked.contains(CGPoint(x: Double(x) / Double(w), y: row)) { continue }
                let i = y * w + x
                let diff = abs(Int(old[i]) - Int(now[i]))
                compared += 1
                if diff < 25 { similar += 1 }
                // 两页都有大块白底时，平均相似率可能很高。另取原图中与左侧或上方
                // 明暗反差大的点，检查新图在这些位置的灰度，额外核实文字与轮廓是否对齐。
                if max(abs(Int(old[i]) - Int(old[i-1])), abs(Int(old[i]) - Int(old[i-w]))) >= 22 {
                    edges += 1
                    if diff < 30 { matchingEdges += 1 }
                }
            }
        }
        if compared > 200 && edges > 12 && similar * 100 >= compared * 80 && matchingEdges * 100 >= edges * 65 {
            return Assessment(reflow: layout)
        }
        let hint = layout == nil ? "" : "文字高度已变化，"
        let message = compared <= 200 || edges <= 12 ? "可对照的画面细节不足" : "选区外的画面变化较大"
        return Assessment(problem: hint + message + "。请核对页面后手动复拍。", reflow: layout, manualOnly: true)
    }
}
#endif
