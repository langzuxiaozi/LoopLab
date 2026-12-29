#if DEBUG
import UIKit
import CryptoKit

/// 只有本次工具启动的进程才能尝试恢复。每次进程只生成一个随机编号，
/// 同一安装的多次启动由此区分，不能拿安装回执代替每页实际命中的证据。
enum LoopLaunch {
    static let id = UUID().uuidString
    static let browse = LoopBuild.browseArgument.flatMap(argument)
    static let viewport = argument("looplab-viewport").flatMap { UUID(uuidString: $0)?.uuidString }

    private static func argument(_ name: String) -> String? {
        let prefix = name + "="
        let matches = ProcessInfo.processInfo.arguments.dropFirst().filter { $0.hasPrefix(prefix) }
        guard matches.count == 1, let raw = matches.first else { return nil }
        let value = String(raw.dropFirst(prefix.count))
        return value.range(of: #"\A[A-Za-z0-9._~-]{1,180}\z"#, options: .regularExpression) != nil ? value : nil
    }
}

/// 无业务导航配置时，利用已存在的系统容器恢复可核实的浏览状态。只在主线程读写 UIKit。
/// 不解码对象、不调用 UIControl 事件、不替用户推入控制器，不打开 URL。
@MainActor
enum LoopPosition {
    // 只接受短的结构化标识。拒绝邮箱、电话号码、用户输入和自由文本。
    private static func safe(_ value: String?) -> String? {
        guard let value, value.range(of: #"\A[A-Za-z_][A-Za-z0-9_.-]{0,95}\z"#,
                                     options: .regularExpression) != nil,
              value.range(of: #"\d{7}"#, options: .regularExpression) == nil,
              !value.hasSuffix(".redact") else { return nil }
        return value
    }

    private static func key(_ page: UIViewController) -> String? {
        if let token = safe(page.restorationIdentifier ?? page.tabBarItem?.accessibilityIdentifier) {
            return token
        }
        // 自定义页面类名可作为稳定标识。多个标准 UINavigationController 绝不能靠下标猜测。
        let content = (page as? UINavigationController)?.viewControllers.first ?? page
        guard Bundle(for: type(of: content)) == .main else { return nil }
        return safe(String(describing: type(of: content)))
    }

    private static func uniquePage(_ tab: UITabBarController, key name: String) -> UIViewController? {
        let candidates = (tab.viewControllers ?? []).filter { key($0) == name }
        return candidates.count == 1 ? candidates.first : nil
    }

    private struct Scroller {
        let view: UIScrollView
        let id: String
        let extent: Int
        let offset: Int
    }

    private struct Page {
        var tabs: UITabBarController?
        var list: Scroller?
    }

    /// 分栏及自定义容器可能保留已加载的旧页面，仅隐藏外层包装视图。逐层核实
    /// 祖先的隐藏状态与裁剪区域，避免误改屏幕外的另一个页签或列表。
    static func visible(_ view: UIView, in window: UIWindow) -> Bool {
        guard view.window === window else { return false }
        var area = view.convert(view.bounds, to: window).intersection(window.bounds)
        var node: UIView? = view
        while let current = node {
            guard !current.isHidden, current.alpha >= 0.01,
                  current.accessibilityIdentifier?.hasSuffix(".redact") != true else { return false }
            if current.clipsToBounds {
                area = area.intersection(current.convert(current.bounds, to: window))
            }
            if area.isEmpty || area.isNull { return false }
            if current === window { return true }
            node = current.superview
        }
        return false
    }

    /// 仅检查已加载、实际可见的控制器。分栏只进入当前显示的列，导航栈只看顶层。
    /// 两个同时展示的页签控制器无法仅凭一个页签名确定归属，直接交给用户。
    private static func page(_ window: UIWindow) -> Page? {
        guard let root = window.rootViewController, root.presentedViewController == nil,
              let rootView = root.viewIfLoaded, visible(rootView, in: window) else { return nil }
        var result = Page()
        var controllers = [root]
        var remaining = 64
        while let current = controllers.popLast() {
            guard let view = current.viewIfLoaded, visible(view, in: window) else { continue }
            guard current.presentedViewController == nil, current.transitionCoordinator == nil,
                  !current.isBeingDismissed, !current.isBeingPresented else { return nil }
            let children: [UIViewController]
            if let tabs = current as? UITabBarController {
                guard result.tabs == nil, let selected = tabs.selectedViewController else { return nil }
                result.tabs = tabs
                children = [selected]
            } else if let nav = current as? UINavigationController {
                guard let visible = nav.visibleViewController else { return nil }
                children = [visible]
            } else {
                // 包括系统分栏与自定义容器。只枚举已有 child，不触发 view 加载。
                children = current.children
            }
            guard children.count <= remaining else { return nil }
            remaining -= children.count
            controllers.append(contentsOf: children)
        }

        // 切换页签前也要检查输入焦点及触摸状态。将“不能安全操作”与“没有列表”分开，
        // 避免用户正在编辑时因没有滚动信息反而被切走。
        var pending: [UIView] = [window]
        var budget = 4096
        while let view = pending.popLast() {
            if view.isHidden || view.alpha < 0.01 { continue }
            guard !view.isFirstResponder else { return nil }
            let children = view.subviews
            budget -= children.count
            guard budget >= 0 else { return nil }
            pending.append(contentsOf: children)
            guard let list = view as? UIScrollView, list.isScrollEnabled, visible(list, in: window) else { continue }
            guard !list.isDragging, !list.isDecelerating, !list.isTracking, !list.isZooming else { return nil }
            guard !(view is UITextView), list.bounds.height > 1, list.bounds.width > 1,
                  list.zoomScale == 1 else { continue }
            let insets = list.adjustedContentInset
            // 顶端静止时 contentOffset.y 通常等于 -insets.top。把顶端平移到 0 后，
            // 最大偏移量就等于内容高度减去可视高度，可视高度要扣除上下两侧的 inset。
            let height = list.contentSize.height - list.bounds.height + insets.top + insets.bottom
            guard height > 1 else { continue }
            let y = list.contentOffset.y + insets.top
            guard height <= 10_000_000, y.isFinite, y >= -0.5, y <= height + 0.5, result.list == nil else { return nil }
            let existing = list.restorationIdentifier ?? list.accessibilityIdentifier
            // 对没有名字的容器仅在唯一、尺寸可重验时使用视图类型。绝不将业务文字作为身份。
            guard let id = safe(existing ?? String(describing: type(of: list))) else { return nil }
            result.list = Scroller(view: list, id: id, extent: Int(height.rounded()),
                                   offset: Int(min(height, max(y, 0)).rounded()))
        }
        return result
    }

    private struct Anchor {
        let id: String
        let top: CGFloat
        let bottom: CGFloat
    }

    /// 只访问系统已显示的单元格，或普通滚动视图中已布局的行。绝不请求数据源生成行、
    /// 扫描业务数据或以界面文字识别记录。虚拟化列表的开销与可见行数相关，与总行数无关。
    private static func anchors(in list: UIScrollView) -> [Anchor] {
        let views: [UIView]
        if let table = list as? UITableView {
            views = table.visibleCells
        } else if let grid = list as? UICollectionView {
            views = grid.visibleCells
        } else {
            // 支持常见的 UIScrollView + UIStackView。上限之外不截断猜测，避免漏掉重名行。
            var rows = [UIView]()
            let children = list.subviews
            guard children.count <= 256 else { return [] }
            for child in children where !child.isHidden && child.alpha >= 0.01 &&
                child.accessibilityIdentifier?.hasSuffix(".redact") != true {
                if let stack = child as? UIStackView {
                    let items = stack.arrangedSubviews
                    guard rows.count + items.count <= 256 else { return [] }
                    rows.append(contentsOf: items)
                } else {
                    rows.append(child)
                }
            }
            views = rows
        }
        guard views.count <= 256 else { return [] }
        return views.compactMap { view in
            guard !view.isHidden, view.alpha >= 0.01, !(view is UITextField), !(view is UITextView),
                  view.accessibilityIdentifier?.hasSuffix(".redact") != true,
                  let token = safe(view.restorationIdentifier ?? view.accessibilityIdentifier) else { return nil }
            let frame = view.convert(view.bounds, to: list)
            guard !frame.isEmpty, frame.minY.isFinite, frame.maxY.isFinite,
                  abs(frame.minY) <= 10_000_000, frame.maxX > list.bounds.minX,
                  frame.minX < list.bounds.maxX else { return nil }
            // 单元格标识可能包含业务对象名。仅保留摘要用于等值判断，不传输原始标识或文案。
            let digest = SHA256.hash(data: Data(token.utf8)).prefix(12).map { String(format: "%02x", $0) }.joined()
            return Anchor(id: digest, top: frame.minY, bottom: frame.maxY)
        }
    }

    static func observe(_ window: UIWindow) -> LLViewport? {
        guard let page = page(window) else { return nil }
        var tabKey: String?
        if let tab = page.tabs {
            guard let selected = tab.selectedViewController, let name = key(selected),
                  uniquePage(tab, key: name) === selected else { return nil }
            tabKey = name
        }
        let list = page.list
        let stack = LoopNavigation.observe(window)
        guard tabKey != nil || list != nil || stack != nil else { return nil }
        var position = LLViewport(tab: tabKey, scroll: list?.id, offset: list?.offset, extent: list?.extent, stack: stack)
        if let view = list?.view {
            let rows = anchors(in: view)
            let top = view.bounds.minY + view.adjustedContentInset.top
            let bottom = view.bounds.maxY - view.adjustedContentInset.bottom
            // 取视口第一条可识别行，保留首行被部分遮住时的负偏移，不依赖原来的 indexPath。
            if let first = rows.lazy.filter({ $0.bottom > top && $0.top < bottom }).min(by: {
                $0.top == $1.top ? $0.id < $1.id : $0.top < $1.top
            }), rows.lazy.filter({ $0.id == first.id }).count == 1, abs(first.top - top) <= 10_000_000 {
                position.anchor = first.id
                position.anchorY = Int((first.top - top).rounded())
            }
        }
        return position
    }

    /// 每次最多变更一个属性，下一帧再次读取真实布局。返回 true 表示必须等落位后再截图。
    static func restore(_ position: LLViewport, in window: UIWindow) -> Bool {
        // 栈恢复有独立的用户接管与停止条件，旧的页签/滚动路径不能绕过它再次跳转。
        if let stack = position.stack, LoopNavigation.observe(window) != stack { return false }
        guard window.isKeyWindow, let page = page(window) else { return false }
        if let name = position.tab {
            guard let tab = page.tabs, let selected = uniquePage(tab, key: name),
                  selected.tabBarItem?.isEnabled == true else { return false }
            if selected !== tab.selectedViewController {
                tab.selectedViewController = selected
                return true
            }
        } else if page.tabs != nil {
            // 容器结构改变，旧的无页签票据不能自动调整任一新页签。
            return false
        }
        guard let id = position.scroll, let offset = position.offset, let list = page.list,
              list.id == id, let extent = position.extent, offset >= 0, offset <= extent else { return false }
        let insets = list.view.adjustedContentInset
        let desired: CGFloat
        if let anchor = position.anchor {
            guard let y = position.anchorY, (-10_000_000...10_000_000).contains(y) else { return false }
            let matches = anchors(in: list.view).filter { $0.id == anchor }
            if matches.count == 1, let row = matches.first {
                // 像素对齐后的 frame 可能有小数。相对位置和绝对位置分别取整会带来一整点误差，
                // 因此直接比较实测相对位置，与 observe 的取整顺序始终一致。
                let current = list.view.bounds.minY + insets.top
                guard (row.top - current).rounded() != CGFloat(y) else { return false }
                // 反解 observe 保存的相对坐标。若原行在视口顶端下方 40 点，
                // 前面新增 100 点内容后，视口也要向下移 100 点才能保留这 40 点。
                desired = row.top - CGFloat(y)
            } else {
                // 虚拟化列表的远处单元格尚未创建，仅在滚动范围不变时允许先回原始位置，
                // 下一帧仍须证明该行真实可见且唯一。重复、范围变化或已到旧位置时不再猜测。
                guard matches.isEmpty, list.view is UITableView || list.view is UICollectionView,
                      list.extent == extent, offset != list.offset else { return false }
                desired = CGFloat(offset)
            }
        } else {
            guard position.anchorY == nil, list.extent == extent, offset != list.offset else { return false }
            desired = CGFloat(offset)
        }
        // 顶端和底端只容忍存储整数时的半点误差。超过有效范围的行交给用户手动定位。
        let limit = list.view.contentSize.height - list.view.bounds.height + insets.top + insets.bottom
        guard desired >= -0.5, desired <= limit + 0.5 else { return false }
        let y = min(limit, max(0, desired)) - insets.top
        guard list.view.contentOffset.y != y else { return false }
        list.view.setContentOffset(CGPoint(x: list.view.contentOffset.x, y: y), animated: false)
        return true
    }
}
#endif
