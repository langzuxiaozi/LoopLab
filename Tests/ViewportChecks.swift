import UIKit

// 替代开发构建生成的常量。测试没有业务导航配置，不读取应用偏好、设备队列或用户截图。
enum LoopBuild {
    static let navigationTabs = ["LLTestTabs"]
    static let navigationPaths = [["LLProfile", "LLSettings", "LLAbout"]]
    static let id = UUID().uuidString
    static let trustedInstalls: Set<String> = [id]
    static let browseArgument: String? = nil
    static let browseKey: String? = nil
}

// 这些类仅存在于隔离测试包，使用宿主实际的无参 ObjC 构造桥。
@objc(LLProfile) final class TestProfile: UIViewController {}
@objc(LLSettings) final class TestSettings: UIViewController {}
@objc(LLAbout) final class TestAbout: UIViewController {}

// 经典 UIKit 自定义容器只把当前选择挂到 children。其余页面只能由公开页签接口查找。
@objc(LLTestTabs) final class TestTabs: UIViewController {
    @objc var viewControllers: [UIViewController] = []
    @objc var selectedIndex: UInt = 0 {
        didSet {
            guard selectedIndex < viewControllers.count else { return }
            for old in children {
                old.willMove(toParent: nil)
                old.view.removeFromSuperview()
                old.removeFromParent()
            }
            let page = viewControllers[Int(selectedIndex)]
            addChild(page)
            view.loopPin(page.view)
            page.didMove(toParent: self)
        }
    }
}

@main
final class ViewportApp: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let configuration = UISceneConfiguration(name: "Checks", sessionRole: session.role)
        configuration.delegateClass = ViewportScene.self
        return configuration
    }
}

/// 在有真实布局、keyWindow 和容器行为的独立场景中调用生产实现。断言失败也回传诊断，
/// 不通过暴露业务界面或注入用户事件来模拟页面恢复。
@MainActor
final class ViewportScene: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private var started = false
    private var passed = [String]()
    private struct Failure: Error { let reason: String }

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let host = UIWindow(windowScene: scene)
        host.rootViewController = UIViewController()
        host.makeKeyAndVisible()
        window = host
    }

    func sceneDidBecomeActive(_ scene: UIScene) {
        guard !started, let window else { return }
        started = true
        Task {
            var failure = ""
            do {
                try await verify(window)
            } catch let error as Failure {
                failure = error.reason
            } catch {
                failure = error.localizedDescription
            }
            // 每次执行均使用新的模拟器容器，只有完整写入的本次结果才由宿主读取。
            do {
                let data = try JSONSerialization.data(withJSONObject: ["passed": passed, "failure": failure])
                let cache = try FileManager.default.url(for: .cachesDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
                try data.write(to: cache.appendingPathComponent("viewport.json"), options: .atomic)
            } catch {
                NSLog("无法写入视口验证结果 %@", error.localizedDescription)
            }
        }
    }

    private func check(_ value: Bool, _ name: String) throws {
        guard value else { throw Failure(reason: name) }
        passed.append(name)
    }

    private func screen(_ key: String) -> UIViewController {
        let page = UIViewController()
        page.tabBarItem = UITabBarItem(title: key, image: nil, tag: 0)
        page.tabBarItem.accessibilityIdentifier = key
        return page
    }

    private func addList(_ page: UIViewController) -> UIScrollView {
        let list = UIScrollView(frame: CGRect(x: 12, y: 100, width: 240, height: 240))
        list.accessibilityIdentifier = "places"
        list.contentInsetAdjustmentBehavior = .never
        list.contentInset = UIEdgeInsets(top: 18, left: 0, bottom: 11, right: 0)
        list.contentSize = CGSize(width: 310, height: 1000)
        page.view.addSubview(list)
        list.contentOffset = CGPoint(x: 12, y: 0)
        return list
    }

    private func settle(_ host: UIWindow, expecting tab: String? = nil) async throws {
        // iOS 18 切换嵌套页签时，最外层导航控制器可能从未参与过渡。
        // 只等根控制器会把动画中的一帧交给 restore，它会正确地拒绝改变页面。
        // 只读已挂载的视图，等待真正选中的页面，不能为检查而加载后台页签。
        func settled(_ page: UIViewController) -> Bool {
            guard page.viewIfLoaded?.window === host, page.transitionCoordinator == nil,
                  !page.isBeingPresented, !page.isBeingDismissed else { return false }
            if let tabs = page as? UITabBarController {
                guard let selected = tabs.selectedViewController else { return false }
                return settled(selected)
            }
            if let nav = page as? UINavigationController {
                guard let visible = nav.visibleViewController else { return false }
                return settled(visible)
            }
            return page.children.allSatisfy { $0.viewIfLoaded?.window !== host || settled($0) }
        }
        for _ in 0..<60 {
            try await Task.sleep(nanoseconds: 40_000_000)
            host.layoutIfNeeded()
            guard host.isKeyWindow, let root = host.rootViewController, settled(root) else { continue }
            if let tab, LoopPosition.observe(host)?.tab != tab { continue }
            return
        }
        throw Failure(reason: "布局未完成，等待" + (tab ?? "控制器过渡结束"))
    }

    /// 页签位于导航栈中的自定义容器内。与真实工程一致，只通过 UIViewController 的公开
    /// 容器关系关联子页面。无需给控制器或列表注册定位回调。
    private func verifyAnchors(_ host: UIWindow) async throws {
        let guide = screen("guide")
        let other = screen("overview")
        let list = addList(guide)
        let row = UIView(frame: CGRect(x: 12, y: 320, width: 200, height: 80))
        row.accessibilityIdentifier = "row.lotus"
        list.addSubview(row)
        let tabs = UITabBarController()
        tabs.viewControllers = [other, guide]
        tabs.selectedViewController = guide
        let shell = UIViewController()
        shell.addChild(tabs)
        tabs.view.frame = shell.view.bounds
        tabs.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        shell.view.addSubview(tabs.view)
        tabs.didMove(toParent: shell)
        host.rootViewController = UINavigationController(rootViewController: shell)
        try await settle(host)
        list.contentOffset = CGPoint(x: 12, y: 318)
        guard let saved = LoopPosition.observe(host) else { throw Failure(reason: "嵌套页面不可见") }
        try check(saved.tab == "guide" && saved.anchor?.count == 24 && saved.anchorY == -16,
                  "嵌套页签保存部分可见的行摘要和负偏移")
        tabs.selectedViewController = other
        // 先证明已离开 guide，再且仅调用一次恢复。下一帧回读验证实际落位。
        try await settle(host, expecting: "overview")
        try check(LoopPosition.restore(saved, in: host) && tabs.selectedViewController === guide,
                  "导航与子容器中的唯一页签可以恢复")
        try await settle(host, expecting: "guide")

        // 在首行前插入 75 pt 的内容。若仍按旧绝对坐标定位，会误差整整 75 pt。
        row.frame.origin.y += 75
        list.contentSize.height += 75
        let start = CGPoint(x: 12, y: 0)
        list.contentOffset = start
        try check(LoopPosition.restore(saved, in: host) && list.contentOffset == CGPoint(x: 12, y: 393),
                  "动态高度变化后按行对齐且保留横向位置")
        let moved = LoopPosition.observe(host)
        try check(saved != moved && saved.matches(moved) && !LoopPosition.restore(saved, in: host),
                  "新尺寸下行身份与相对偏移一致，复拍通过且恢复幂等")
        row.accessibilityIdentifier = "row.other"
        try check(!saved.matches(LoopPosition.observe(host)), "位置相同而行身份不同不能通过复拍")
        list.contentOffset = start
        try check(!LoopPosition.restore(saved, in: host) && list.contentOffset == start, "原行消失时不盲滚")
        row.accessibilityIdentifier = "row.lotus"
        let duplicate = UIView(frame: CGRect(x: 12, y: 500, width: 200, height: 80))
        duplicate.accessibilityIdentifier = row.accessibilityIdentifier
        list.addSubview(duplicate)
        try check(!LoopPosition.restore(saved, in: host) && list.contentOffset == start, "同名锚点存在歧义时保持原位")
        duplicate.removeFromSuperview()
        row.accessibilityIdentifier = "row.redact"
        list.contentOffset = CGPoint(x: 12, y: 393)
        try check(LoopPosition.observe(host)?.anchor == nil, "明确遮罩的行标识不生成摘要")
    }

    /// 只为当前测试生成列表。用真实 UITableView 的复用机制检查定位不访问不可见的数据。
    private final class Stops: UITableViewController {
        var requested = 0

        override func tableView(_ tableView: UITableView, numberOfRowsInSection section: Int) -> Int { 512 }

        override func tableView(_ tableView: UITableView, cellForRowAt indexPath: IndexPath) -> UITableViewCell {
            requested += 1
            let cell = tableView.dequeueReusableCell(withIdentifier: "stop")
                ?? UITableViewCell(style: .default, reuseIdentifier: "stop")
            cell.accessibilityIdentifier = "stop.\(indexPath.row)"
            return cell
        }
    }

    private func verifyCells(_ host: UIWindow) async throws {
        let stops = Stops(style: .plain)
        guard let table = stops.tableView else { throw Failure(reason: "测试列表未加载") }
        table.restorationIdentifier = "stops"
        table.rowHeight = 60
        table.estimatedRowHeight = 0
        table.contentInsetAdjustmentBehavior = .never
        host.rootViewController = stops
        try await settle(host)
        table.contentOffset.y = 6_020
        table.layoutIfNeeded()
        let before = stops.requested
        guard let saved = LoopPosition.observe(host) else { throw Failure(reason: "无法读取长列表") }
        try check(saved.anchor != nil && stops.requested == before, "长列表只读取已有可见单元格")
        table.contentOffset.y = 0
        table.layoutIfNeeded()
        try check(!saved.matches(LoopPosition.observe(host)) && LoopPosition.restore(saved, in: host),
                  "行尚未加载时仅允许回到同尺寸列表的旧位置")
        table.layoutIfNeeded()
        try check(saved.matches(LoopPosition.observe(host)), "虚拟化列表重新显示后必须查到同一行")
    }

    /// 仅复用真机票据的点坐标。固定画布和候选，不依赖模拟器机型、字号和实时视图树。
    /// 让真实的 ranked、targets 与 matches 三个入口处理同一份数据，避免复制生产排序规则。
    private func verifySelection() throws {
        let size = CGSize(width: 440, height: 956)
        let mark = CGRect(x: 12.67, y: 123, width: 80, height: 49.33)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        // 在选区外留出清晰边缘。相同图片必须能通过背景检查，才可归因于元素身份不符。
        let image = UIGraphicsImageRenderer(size: size, format: format).image { context in
            UIColor.white.setFill()
            context.fill(CGRect(origin: .zero, size: size))
            UIColor.black.setFill()
            context.fill(CGRect(x: 0, y: 440, width: size.width, height: 120))
        }
        func element(_ id: String, _ frame: CGRect, inferred: Bool = false) -> LoopCapture.Element {
            LoopCapture.Element(rect: frame, description: id, identifier: id, label: "", role: "SwiftUI",
                                site: "0123456789abcdef", location: nil, inferred: inferred)
        }
        let list = element("guide.list", CGRect(x: 0, y: 167, width: 440, height: 755))
        let card = element("guide.place.longjing", CGRect(x: 20, y: 167, width: 400, height: 88))
        let title = element("ll6.Text.title", CGRect(x: 24, y: 135, width: 64, height: 20), inferred: true)
        let count = element("ll6.Text.count", CGRect(x: 350, y: 135, width: 66, height: 20), inferred: true)
        func frame(_ elements: [LoopCapture.Element]) -> LoopCapture {
            LoopCapture(image: image, screen: "Guide", elements: elements, environment: "", browse: nil, viewport: nil)
        }
        let partial = frame([list, card])
        let full = frame([list, card, count, title])
        try check(partial.targets(around: mark) == nil, "框选仅擦过列表和卡片时不推定目标")
        try check(full.ranked(around: mark).map(\.identifier) == [title.identifier],
                  "框内标题优先且排除仅擦边的显式标识")

        // 轻点时探针中心在控件内。宽框同时包住两个控件中心，但框心落在两者之间。
        let probe = CGRect(x: 19, y: 132, width: 16, height: 16)
        try check(full.ranked(around: probe).first?.identifier == title.identifier, "偏离标题中心的点按仍能选中")
        let wide = CGRect(x: 12, y: 120, width: 416, height: 52)
        try check(Set(full.ranked(around: wide).map(\.identifier)) == [title.identifier, count.identifier],
                  "宽框保留框内多个控件并排除底部擦边")

        // 用卡片自身范围取得合法身份，再把它放进早期版本可能产生的错误标题票据。
        // 屏幕、选区和图像全部相同，只有框内身份正确的样本可以通过复拍。
        func ticket(_ source: CGRect) -> LLTicket {
            LLTicket(id: UUID().uuidString, note: "选区测试", kind: "fix", created: 0, sent: false,
                     installID: UUID().uuidString, screen: full.screen, context: "",
                     rect: [mark.minX / size.width, mark.minY / size.height,
                            mark.width / size.width, mark.height / size.height],
                     elements: full.targets(around: source))
        }
        let wrong = ticket(card.rect)
        try check(wrong.elements?.first?.identifier == card.identifier &&
                  full.matches(before: image, ticket: ticket(mark)) &&
                  !full.matches(before: image, ticket: wrong), "图像相同时仅擦边的卡片不能作为标题复拍依据")
        try verifyRowIdentity(image)
        try verifyRepeatedControls(image)
        try verifyReflow()
    }

    /// 两个价格标签共用业务 ID，排序后坐标和 ID 仍相同，数据却已互换。
    /// 要同时从旧票据和当前帧拒绝歧义，防止滚动后只有一个可见实例时误认。
    private func verifyRepeatedControls(_ image: UIImage) throws {
        typealias Element = LoopCapture.Element
        let id = "product.price"
        let site = "0123456789abcdef"
        let first = CGRect(x: 24, y: 120, width: 120, height: 32)
        let second = first.offsetBy(dx: 0, dy: 90)
        func price(_ label: String, _ rect: CGRect, bound: Bool = true) -> Element {
            Element(rect: rect, description: label, identifier: id, label: label, role: "UILabel",
                    site: bound ? site : nil, location: nil, inferred: false)
        }
        func frame(_ elements: [Element]) -> LoopCapture {
            var clean = elements
            LoopCapture.resolveRows(&clean)
            return LoopCapture(image: image, screen: "Market", elements: clean, environment: "", browse: nil, viewport: nil)
        }
        func ticket(_ capture: LoopCapture) -> LLTicket {
            let size = image.size
            return LLTicket(id: UUID().uuidString, note: "价格", kind: "fix", created: 0, sent: false,
                            installID: UUID().uuidString, screen: capture.screen, context: "",
                            rect: [first.minX / size.width, first.minY / size.height,
                                   first.width / size.width, first.height / size.height],
                            elements: capture.targets(around: first))
        }
        let single = frame([price("100", first)])
        let unique = ticket(single)
        try check(single.reidentified(unique)?.identifier == id, "唯一的业务 ID 能正常复拍")
        for bound in [true, false] {
            let pair = frame([price("100", first, bound: bound), price("200", second, bound: bound)])
            let swapped = frame([price("200", first, bound: bound), price("100", second, bound: bound)])
            let old = ticket(pair)
            let primary = old.elements?.first
            try check(primary?.identityKind == .business && primary?.isAmbiguous == true &&
                      primary?.site == (bound ? site : nil), "业务 ID 重复时保留声明和歧义")
            try check(swapped.reidentified(old) == nil && single.reidentified(old) == nil &&
                      swapped.reidentified(unique) == nil, "新旧任一帧重复都拒绝认领")
        }
        let marker = Element(rect: first, description: "", identifier: id, label: "", role: "SwiftUI",
                             site: site, location: "Card.swift:2", inferred: false)
        let mirror = frame([marker, price("100", first, bound: false)])
        try check(mirror.elements.allSatisfy { !$0.ambiguous }, "SwiftUI 同一控件的背景与无障碍节点只计一次")
        let distinct = frame([marker, price("200", second, bound: false)])
        try check(distinct.elements.allSatisfy { $0.ambiguous }, "不同位置的同名原生控件不能当作镜像")
        let anchored = Element(rect: first, description: "", identifier: "llswift.abcdefghijklmnopabcd",
                               label: "", role: "UILabel", site: site, location: nil, inferred: false, creationAnchor: true)
        let repeated = ticket(frame([anchored, anchored]))
        try check(repeated.elements?.first?.isCreation == true && repeated.elements?.first?.isAmbiguous == true &&
                  frame([anchored]).reidentified(repeated) == nil, "重复创建实例保留创建来源并拒绝手动认领")
    }

    /// 构造真实的多段排版重排。变高后的横线必须按实测增量对齐，且重名、错位与错页不能降级。
    private func verifyReflow() throws {
        let size = CGSize(width: 440, height: 956)
        let box = CGRect(x: 24, y: 310, width: 392, height: 133)
        func frame(_ delta: CGFloat, extent: Int, offset: Int = 0, duplicate: Bool = false,
                   text: String = "公司介绍", invert: Bool = false) -> LoopCapture {
            let format = UIGraphicsImageRendererFormat()
            format.scale = 1
            let image = UIGraphicsImageRenderer(size: size, format: format).image { context in
                (invert ? UIColor.black : UIColor.white).setFill()
                context.fill(CGRect(origin: .zero, size: size))
                (invert ? UIColor.white : UIColor.black).setFill()
                for row in 0..<7 {
                    context.fill(CGRect(x: 24, y: 474 + CGFloat(row * 68) + delta, width: 392, height: 24))
                }
            }
            let rect = CGRect(x: box.minX, y: box.minY, width: box.width, height: box.height + delta)
            let title = LoopCapture.Element(rect: rect, description: "", identifier: "", label: text, role: "UILabel",
                                            site: nil, location: nil, inferred: false)
            let scroll = LoopCapture.Element(rect: CGRect(origin: .zero, size: size), description: "",
                                             identifier: "about.scroll", label: "", role: "UIScrollView",
                                             site: nil, location: nil, inferred: false)
            return LoopCapture(image: image, screen: "Test • 440×956", elements: duplicate ? [title, title, scroll] : [title, scroll],
                               environment: "", browse: nil,
                               viewport: LLViewport(tab: nil, scroll: "about.scroll", offset: offset, extent: extent))
        }
        let old = frame(0, extent: 5136)
        let ticket = LLTicket(id: UUID().uuidString, note: "增大字号", kind: "fix", created: 0, sent: true,
                              installID: UUID().uuidString, screen: old.screen, context: "",
                              rect: [0.05, 0.32, 0.9, 0.15], elements: old.targets(around: box), viewport: old.viewport)
        func assess(_ now: LoopCapture) -> LoopCapture.Assessment { now.assess(before: old.image, ticket: ticket) }
        let correct = assess(frame(18.67, extent: 5155))
        try check(correct.problem == nil && correct.reflow != nil, "同一标签使内容增高 19 点仍可自动复拍")
        try check(assess(frame(-19, extent: 5117)).problem == nil, "内容缩短时反向对齐")
        try check(assess(frame(19, extent: 5136)).manualOnly, "没有重排证据时不平移图像")
        try check(assess(frame(19, extent: 5155, invert: true)).manualOnly, "页面身份匹配但背景差异大需预览确认")
        for (name, capture) in [("重复文字", frame(19, extent: 5155, duplicate: true)),
                                ("文字不同", frame(19, extent: 5155, text: "另一页面")),
                                ("滚动偏移", frame(19, extent: 5155, offset: 1)),
                                ("增量不符", frame(19, extent: 5200))] {
            let result = assess(capture)
            try check(result.problem != nil && !result.manualOnly, name + "禁止自动或手动跳过校验")
        }
    }

    /// 两张卡片使用完全相同的子控件模板，只有已经求值的业务 ID 不同。
    /// 复用上一组的同一张底图，保证拒绝错行来自身份校验，并非偶然的像素差异。
    private func verifyRowIdentity(_ image: UIImage) throws {
        typealias Element = LoopCapture.Element
        let site = "0123456789abcdef", key = "ll6.Text.abcdefghijklmnop"
        let first = "guide.place.longjing", second = "guide.place.westlake"
        func card(_ id: String, _ y: CGFloat) -> Element {
            Element(rect: CGRect(x: 20, y: y, width: 380, height: 90), description: id, identifier: id,
                    label: "", role: "SwiftUI", site: site, location: nil, inferred: false)
        }
        func child(_ y: CGFloat) -> Element {
            Element(rect: CGRect(x: 100, y: y + 40, width: 116, height: 19), description: key,
                    identifier: key, label: "", role: "SwiftUI · Text（动态行）", site: "abcde0123456789f",
                    location: nil, inferred: true, row: .init(site: site, staticLength: 12))
        }
        func frame(_ elements: [Element]) -> LoopCapture {
            var resolved = elements
            LoopCapture.resolveRows(&resolved)
            return LoopCapture(image: image, screen: "Guide", elements: resolved,
                               environment: "", browse: nil, viewport: nil)
        }
        // 刻意打乱父子顺序，验证关联只依赖源码、可见范围与稳定实例键。
        let original = frame([child(160), card(second, 260), card(first, 160), child(260)])
        let selected = child(160).rect
        let hit = original.elements[0]
        try check(hit.identifiedRowChild && hit.identifier == key + ".0dd91a17da2003aa28399cacd9f65ee6" &&
                  original.elements[3].identifiedRowChild && original.elements[3].identifier != hit.identifier,
                  "同一控件模板的两条业务记录分开定位")
        let size = image.size
        let ticket = LLTicket(id: UUID().uuidString, note: "行内文字", kind: "fix", created: 0,
                              sent: false, installID: UUID().uuidString, screen: original.screen, context: "",
                              rect: [selected.minX / size.width, selected.minY / size.height,
                                     selected.width / size.width, selected.height / size.height],
                              elements: original.targets(around: selected))
        let restored = frame([card(first, 160), child(160)])
        try check(ticket.elements?.first?.identifier == hit.identifier &&
                  restored.matches(before: image, ticket: ticket), "行内文字优先于父卡片，相同行可通过复拍")
        try check(!frame([card(second, 160), child(160)]).matches(before: image, ticket: ticket),
                  "像素与位置均相同时拒绝另一业务行代替复拍")
        func unresolved(_ others: [Element]) -> Bool {
            let copy = frame([child(160)] + others)
            return copy.elements[0].role == Element.repeatedRole && copy.reidentified(ticket) == nil
        }
        try check(unresolved([]), "仅有一个可见子模板也不能推定缺失的行身份")
        try check(unresolved([card("guide.place.", 160)]), "动态部分为空时不能只用前缀定位")
        try check(unresolved([card(first, 160), card(first, 260)]), "重复业务 ID 降级")
        try check(unresolved([card(first, 160), card(second, 160)]), "重叠父行没有唯一归属时降级")
        try check(unresolved([card(first, 160), child(160)]), "同一父行重复产生相同子模板时降级")
    }

    /// 在本次临时模拟器应用容器内驱动真实的详情按钮和存储入口。只有纯色背景，
    /// 无法满足自动图像校验，因而可独立验证取消、手动保存和验收之间的边界。
    private func verifyManualCapture(_ host: UIWindow) async throws {
        let store = LoopStore.shared
        let root = try await store.prepare()
        let id = UUID().uuidString
        let image = UIGraphicsImageRenderer(size: CGSize(width: 200, height: 300)).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: 200, height: 300))
        }
        let ticket = LLTicket(id: id, note: "测试手动复拍", kind: "fix", created: 0, sent: true,
                              installID: LoopBuild.id, screen: "Host", context: "", rect: [0.1, 0.1, 0.2, 0.2],
                              viewport: LLViewport(tab: "about", scroll: nil, offset: nil, extent: nil))
        let round = LLRound(number: 1, request: ticket.note, reply: "待复拍", installID: LoopBuild.id, result: "fixed")
        let report = LLReport(id: id, state: "waiting", message: "自动恢复已超时", rounds: [round])
        let prefix = root.appendingPathComponent("out/\(id)").path
        try image.pngData()?.write(to: URL(fileURLWithPath: prefix + ".base.png"))
        try JSONEncoder().encode(ticket).write(to: URL(fileURLWithPath: prefix + ".json"))
        try JSONEncoder().encode(report).write(to: root.appendingPathComponent("in/\(id).json"))
        let records = try await store.all()
        let frame = LoopCapture(image: image, screen: "Host", elements: [], environment: "", browse: nil, viewport: ticket.viewport)
        let other = LoopCapture(image: image, screen: "Other", elements: [], environment: "", browse: nil, viewport: ticket.viewport)
        do {
            _ = try await store.saveAfter(other, for: records, confirmed: true)
            throw Failure(reason: "禁止手动保存另一页面")
        } catch LoopStore.Failure.mismatch { }
        let automatic = try await store.saveAfter(frame, for: records)
        let updated = try await store.all()
        try check(!automatic && updated.first?.progress?.contains("手动复拍") == true, "自动复拍失败时显示具体原因")
        let inbox = LoopInbox(frame: host.bounds)
        inbox.recapture = { frame }
        host.addSubview(inbox)
        defer { inbox.removeFromSuperview() }
        inbox.update(updated)
        func tap(_ key: String) throws {
            var views: [UIView] = [inbox]
            while let view = views.popLast() {
                if let button = view as? UIButton, button.accessibilityIdentifier == "loop." + key {
                    button.sendActions(for: .touchUpInside)
                    return
                }
                views.append(contentsOf: view.subviews)
            }
            throw Failure(reason: "未找到按钮 " + key)
        }
        try tap("item.0")
        try tap("recapture")
        try check(inbox.isPreviewing, "复拍按钮先打开业务截图预览")
        try tap("cancelCapture")
        // 同步 sendActions 在当前 UIKit 事件结束前仍可能保留触发按钮及祖先视图。
        // 先核对视图已移除，再等下一次事件循环，验证轮询可以继续。
        guard !inbox.subviews.contains(where: { $0.accessibilityViewIsModal }) else {
            throw Failure(reason: "取消后仍有预览遮罩")
        }
        try await settle(host)
        try check(!inbox.isPreviewing && !FileManager.default.fileExists(atPath: prefix + ".1.after.png"), "取消不保存")
        try tap("recapture")
        try tap("confirmCapture")
        for _ in 0..<100 where inbox.isPreviewing { try await Task.sleep(nanoseconds: 20_000_000) }
        let data = try Data(contentsOf: URL(fileURLWithPath: prefix + ".1.match.json"))
        let proof = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        try check(proof?["manual"] as? Bool == true && FileManager.default.fileExists(atPath: prefix + ".1.after.png")
                  && !FileManager.default.fileExists(atPath: prefix + ".1.decision.json"), "手动保存有独立证明且不代替验收")
        let duplicate = try await store.saveAfter(frame, for: records, confirmed: true)
        try check(!duplicate, "旧预览不能覆盖已提交的复拍图")
    }

    private func verifyNavigation(_ host: UIWindow) async throws {
        let tabs = UITabBarController()
        let home = UINavigationController(rootViewController: UIViewController())
        let profile = UINavigationController(rootViewController: TestProfile())
        tabs.viewControllers = [home, profile]
        let shell = UIViewController()
        shell.addChild(tabs)
        shell.view.loopPin(tabs.view)
        tabs.didMove(toParent: shell)
        host.rootViewController = shell
        try await settle(host)
        let path = LoopBuild.navigationPaths[0]
        // 未经允许的类型绝不通过字符串实例化。用户在另一个页面时也不得重置已有历史。
        let forbidden = LoopNavigation()
        try check(!forbidden.advance(["LLProfile", "LLAbout"], in: host) && tabs.selectedViewController === home,
                  "未登记的路径不触发跳转")
        let restore = LoopNavigation()
        restore.watch(host)
        try check(restore.advance(path, in: host) && tabs.selectedViewController === profile &&
                  profile.viewControllers.count == 1, "自定义容器找到唯一的根页签")
        try await settle(host)
        try check(restore.advance(path, in: host) && profile.topViewController is TestSettings, "只构造第一层浏览页")
        try await settle(host)
        try check(restore.advance(path, in: host) && profile.topViewController is TestAbout, "核对前缀后构造第二层")
        try await settle(host)
        try check(!restore.advance(path, in: host) && restore.restoredLayers == 2 &&
                  LoopPosition.observe(host)?.stack == path, "最终实测栈与自动恢复层数一致")
        let already = LoopNavigation()
        try check(!already.advance(path, in: host) && already.restoredLayers == nil &&
                  profile.viewControllers.count == 3, "原本已经在目标页不算自动跳转")
        profile.setViewControllers([TestProfile(), UIViewController()], animated: false)
        try await settle(host)
        let changed = LoopNavigation()
        _ = changed.advance(path, in: host)
        try check(profile.viewControllers.count == 2 && changed.restoredLayers == nil, "路径不一致不弹栈、不覆盖")
        let second = UINavigationController(rootViewController: TestProfile())
        tabs.viewControllers = [home, profile, second]
        tabs.selectedViewController = home
        try await settle(host)
        let duplicate = LoopNavigation()
        try check(duplicate.advance(path, in: host) && tabs.selectedViewController === home,
                  "同名根控制器存在歧义时不切换")
        duplicate.stop()
        try check(!duplicate.advance(path, in: host) && duplicate.restoredLayers == nil, "用户接手后不续跳")
        let custom = TestTabs()
        let hidden = UINavigationController(rootViewController: TestProfile())
        custom.viewControllers = [UINavigationController(rootViewController: UIViewController()), hidden]
        custom.selectedIndex = 0
        host.rootViewController = custom
        try await settle(host)
        let newRun = LoopNavigation()
        try check(hidden.parent == nil && newRun.advance(path, in: host) &&
                  custom.selectedIndex == 1 && hidden.parent === custom, "选择尚未挂载的自定义页签")
        for _ in 0..<3 {
            try await settle(host)
            _ = newRun.advance(path, in: host)
        }
        try check(newRun.restoredLayers == 2 && LoopNavigation.observe(host) == path,
                  "自定义页签逐层恢复后核对真实路径")
    }

    private func verify(_ host: UIWindow) async throws {
        let initial = UITabBarController()
        let detail = screen("guide")
        let originalList = addList(detail)
        initial.viewControllers = [screen("overview"), detail]
        initial.selectedViewController = detail
        host.rootViewController = initial
        try await settle(host)
        originalList.contentOffset = CGPoint(x: 0, y: 318)
        guard let saved = LoopPosition.observe(host) else { throw Failure(reason: "无法读取初始页面") }
        try check(saved == LLViewport(tab: "guide", scroll: "places", offset: 336, extent: 789),
                  "快照包含稳定标识、内容内边距及可滚动范围")

        // 重建容器并交换页签顺序，保证命中来自 ID 而非索引或原对象引用。
        let tabs = UITabBarController()
        let other = screen("overview")
        let guide = screen("guide")
        let list = addList(guide)
        tabs.viewControllers = [guide, other]
        tabs.selectedViewController = other
        host.rootViewController = tabs
        try await settle(host)
        let start = list.contentOffset
        try check(LoopPosition.restore(saved, in: host) && tabs.selectedViewController === guide &&
                  list.contentOffset == start, "页签重排后第一步仅切换到唯一目标")
        try await settle(host)
        try check(LoopPosition.restore(saved, in: host) && list.contentOffset == CGPoint(x: 12, y: 318),
                  "第二步恢复纵向位置且保留横向位置")
        try check(LoopPosition.observe(host) == saved && !LoopPosition.restore(saved, in: host),
                  "回读位置一致，重复恢复无动作")

        // 页面已匹配时，列表数据变化或候选不唯一都不能修改原来的滚动位置。
        list.contentOffset = start
        list.contentSize.height += 100
        try check(!LoopPosition.restore(saved, in: host) && list.contentOffset == start, "内容高度改变时不滚动")
        list.contentSize.height -= 100
        list.accessibilityIdentifier = "other"
        try check(!LoopPosition.restore(saved, in: host) && list.contentOffset == start, "列表标识改变时不滚动")
        list.accessibilityIdentifier = "places"
        let duplicate = addList(guide)
        try check(!LoopPosition.restore(saved, in: host) && list.contentOffset == start &&
                  duplicate.contentOffset == start, "重复可见滚动容器均不调整")
        duplicate.removeFromSuperview()

        tabs.selectedViewController = other
        try await settle(host)
        guide.tabBarItem.isEnabled = false
        try check(!LoopPosition.restore(saved, in: host) && tabs.selectedViewController === other, "禁用页签不切换")
        guide.tabBarItem.isEnabled = true
        guide.tabBarItem.accessibilityIdentifier = "renamed"
        try check(!LoopPosition.restore(saved, in: host) && tabs.selectedViewController === other, "原页签失效时不切换")
        guide.tabBarItem.accessibilityIdentifier = "guide"
        tabs.viewControllers = [guide, other, screen("guide")]
        tabs.selectedViewController = other
        try await settle(host)
        try check(!LoopPosition.restore(saved, in: host) && tabs.selectedViewController === other, "重复页签标识不切换")
        try await verifyAnchors(host)
        try await verifyCells(host)
        try verifySelection()
        try await verifyManualCapture(host)
        try await verifyNavigation(host)
    }
}
