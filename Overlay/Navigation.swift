#if DEBUG
import UIKit

/// 只复用宿主已经装配好的导航根。清单在 Debug 编译时固定，票据只用来做全路径匹配。
/// 普通 App、未登记路径、弹窗、歧义分栏和非默认初始化的页面都不会触发构造。
@MainActor
final class LoopNavigation {
    private struct Destination {
        let tabs: UIViewController?
        let nav: UINavigationController
    }

    #if LOOPLAB_NAVIGATION
    private static let paths = LoopBuild.navigationPaths
    #else
    private static let paths: [[String]] = []
    #endif

    // 按运行时类型身份反查清单。即使宿主含有匿名或嵌套 Swift 类型，也不尝试将其转成 ObjC 名称。
    private static let names: [ObjectIdentifier: String] = {
        var result = [ObjectIdentifier: String]()
        for name in Set(paths.flatMap({ $0 })) {
            guard let type = NSClassFromString(name) as? UIViewController.Type else { continue }
            let key = ObjectIdentifier(type)
            if result[key] != nil { return [:] }
            result[key] = name
        }
        return result
    }()

    private static func registered(_ page: UIViewController) -> String? {
        names[ObjectIdentifier(type(of: page))]
    }

    private static func isTabHost(_ page: UIViewController) -> Bool {
        if page is UITabBarController { return true }
        #if LOOPLAB_NAVIGATION
        return LoopBuild.navigationTabs.contains { NSClassFromString($0) === type(of: page) }
        #else
        return false
        #endif
    }

    private static func current(_ host: UIViewController) -> UIViewController? {
        if let tabs = host as? UITabBarController { return tabs.selectedViewController }
        #if LOOPLAB_NAVIGATION
        return LLTabCurrent(host)
        #else
        return nil
        #endif
    }

    private static func children(_ host: UIViewController) -> [UIViewController]? {
        if let tabs = host as? UITabBarController { return tabs.viewControllers }
        #if LOOPLAB_NAVIGATION
        return LLTabChildren(host)
        #else
        return nil
        #endif
    }

    /// 只判断已挂载的可见容器，未选中的 Tab 读取已有的根控制器类型，不加载其 view。
    /// 发现同一根类型的两个候选时停止，不按数组次序猜测。限制遍历量，避免病态容器层次。
    private static func destination(in window: UIWindow, rootName: String?) -> Destination? {
        guard !paths.isEmpty, let root = window.rootViewController else { return nil }
        var nodes = [root], candidates = [Destination]()
        var remaining = 64
        func include(_ nav: UINavigationController, _ tabs: UIViewController?) {
            guard let first = nav.viewControllers.first else { return }
            guard let name = registered(first) else { return }
            guard rootName.map({ $0 == name }) ?? paths.contains(where: { $0.first == name }) else { return }
            candidates.append(Destination(tabs: tabs, nav: nav))
        }
        while let page = nodes.popLast() {
            guard let view = page.viewIfLoaded, LoopPosition.visible(view, in: window) else { continue }
            guard page.presentedViewController == nil, page.transitionCoordinator == nil,
                  !page.isBeingPresented, !page.isBeingDismissed else { return nil }
            if isTabHost(page) {
                guard let selected = current(page), selected.presentedViewController == nil,
                      selected.transitionCoordinator == nil, let tabs = children(page), tabs.count <= 32 else { return nil }
                let choices = rootName == nil ? [selected] : tabs
                for case let nav as UINavigationController in choices { include(nav, page) }
            } else if let nav = page as? UINavigationController {
                include(nav, nil)
                if let top = nav.topViewController { nodes.append(top) }
                remaining -= 1
            } else {
                remaining -= page.children.count
                nodes.append(contentsOf: page.children)
            }
            guard remaining >= 0 else { return nil }
        }
        return candidates.count == 1 ? candidates.first : nil
    }

    private static func shown(_ nav: UINavigationController, in window: UIWindow) -> [String]? {
        guard (1...8).contains(nav.viewControllers.count), nav.transitionCoordinator == nil,
              let top = nav.topViewController, nav.visibleViewController === top,
              top.presentedViewController == nil, top.transitionCoordinator == nil,
              let view = top.viewIfLoaded, LoopPosition.visible(view, in: window) else { return nil }
        // compactMap 会丢掉未登记的中间页。必须再核对总层数，否则「列表、登录、详情」
        // 会被误读成已经批准的「列表、详情」，恢复流程可能继续在错误的栈上推入页面。
        let actual = nav.viewControllers.compactMap(registered)
        return actual.count == nav.viewControllers.count ? actual : nil
    }

    /// 实际采集与完成后复核使用同一条路径。只记录已有白名单中的类名，绝不序列化页面对象。
    static func observe(_ window: UIWindow) -> [String]? {
        guard let nav = destination(in: window, rootName: nil)?.nav,
              let stack = shown(nav, in: window), paths.contains(stack) else { return nil }
        return stack
    }

    /// 被动监听真实触摸。用户接手后，不再跳页，也不把后续手动操作计作自动导航。
    private final class Touch: UIGestureRecognizer {
        var touched = false
        override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
            touched = true
            state = .failed
        }
    }
    private weak var touch: Touch?
    private var stopped = false
    private var pushed = 0
    private var selected = false
    private var expectedDepth: Int?
    private(set) var restoredLayers: Int?

    func watch(_ window: UIWindow) {
        guard !Self.paths.isEmpty, !stopped, touch == nil else { return }
        let observer = Touch(target: nil, action: nil)
        observer.cancelsTouchesInView = false
        observer.delaysTouchesBegan = false
        observer.delaysTouchesEnded = false
        window.addGestureRecognizer(observer)
        touch = observer
    }

    func stop() {
        stopped = true
        if let touch { touch.view?.removeGestureRecognizer(touch) }
    }

    /// 每次至多切换一个页签或压入一层。只有下一次观察到预期深度后才允许继续。
    /// 不弹出任何既有页面，也不关闭弹窗。返回 true 表示本帧尚处于恢复中。
    func advance(_ requested: [String], in window: UIWindow) -> Bool {
        #if LOOPLAB_NAVIGATION
        guard !stopped, touch?.touched != true,
              let path = Self.paths.first(where: { $0 == requested }), let first = path.first else {
            stop()
            return false
        }
        guard window.isKeyWindow, window.windowScene?.activationState == .foregroundActive,
              let destination = Self.destination(in: window, rootName: first) else { return true }
        let nav = destination.nav
        guard nav.presentedViewController == nil, nav.transitionCoordinator == nil,
              nav.topViewController?.presentedViewController == nil else { return true }
        // 键盘输入、滚动与动画期间等待。首页可以有多个滚动区域，不依赖单列表匹配。
        var views: [UIView] = [window]
        var budget = 4096
        while let view = views.popLast() {
            if view.isHidden || view.alpha < 0.01 { continue }
            if view.isFirstResponder { stop(); return false }
            if let list = view as? UIScrollView, list.isTracking || list.isDragging || list.isDecelerating { return true }
            budget -= view.subviews.count
            guard budget >= 0 else { return true }
            views.append(contentsOf: view.subviews)
        }
        if let tabs = destination.tabs, Self.current(tabs) !== nav {
            guard !selected, pushed == 0, nav.viewControllers.count == 1, nav.tabBarItem?.isEnabled == true,
                  let current = Self.current(tabs) as? UINavigationController,
                  current.viewControllers.count == 1, current.topViewController?.presentedViewController == nil else {
                stop()
                return false
            }
            selected = true
            if let system = tabs as? UITabBarController {
                system.selectedViewController = nav
            } else if !LLTabSelect(tabs, nav) {
                stop()
                return false
            }
            return true
        }
        guard let actual = Self.shown(nav, in: window) else { return true }
        // 路径前缀验证每一层的类型，expectedDepth 则检查上次 push 的实际效果。
        // 若宿主自行退回了一层，剩下的路径仍是合法前缀，但继续 push 会重复打开页面。
        guard path.starts(with: actual), expectedDepth == nil || expectedDepth == actual.count else {
            stop()
            return false
        }
        if path == actual {
            // 宿主自己恢复到目标页也能得到相同路径。只有从根开始逐层推入，
            // 才能给 Mac 提供本次启动完整执行了自动导航的证据。
            if pushed == path.count - 1 { restoredLayers = pushed }
            stop()
            return false
        }
        // 工厂输入来自编译时固定的路径，绝不把标注字段直接当类名或选择器执行。
        let name = path[actual.count]
        guard let page = LLCreateBrowsePage(name), Self.registered(page) == name else {
            stop()
            return false
        }
        expectedDepth = actual.count + 1
        nav.pushViewController(page, animated: false)
        pushed += 1
        return true
        #else
        return false
        #endif
    }
}
#endif
