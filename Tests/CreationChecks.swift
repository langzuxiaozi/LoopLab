import UIKit

// Swift 业务样例在独立模块中插桩并编译。与 Objective-C 的桥接头入口分别调用。
@_silgen_name("LLMakeSwiftLabel")
@MainActor private func makeSwiftLabel() -> UILabel

@main
final class CreationApp: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let configuration = UISceneConfiguration(name: "Creation", sessionRole: session.role)
        configuration.delegateClass = CreationScene.self
        return configuration
    }
}

@MainActor
final class CreationScene: UIResponder, UIWindowSceneDelegate {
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
            do {
                // 覆盖安装会保留旧结果。按构建号分别发布，宿主只读取本次完整结果。
                let result: [String: Any] = ["build": LoopBuild.id, "passed": passed, "failure": failure]
                let data = try JSONSerialization.data(withJSONObject: result)
                let cache = try FileManager.default.url(for: .cachesDirectory, in: .userDomainMask,
                                                        appropriateFor: nil, create: true)
                try data.write(to: cache.appendingPathComponent("creation-\(LoopBuild.id).json"), options: .atomic)
            } catch {
                NSLog("无法写入创建锚点验证结果 %@", error.localizedDescription)
            }
        }
    }

    private func check(_ value: Bool, _ name: String) throws {
        guard value else { throw Failure(reason: name) }
        passed.append(name)
    }

    private func verify(_ host: UIWindow) async throws {
        guard let page = host.rootViewController?.view else { throw Failure(reason: "业务窗口未就绪") }
        let first = LoopBuild.id == LoopBuild.original
        let labels = [(note: "objc", title: "OC", label: LLMakeOCLabel()),
                      (note: "swift", title: "Swift", label: makeSwiftLabel())]
        page.backgroundColor = .systemBackground
        // 两版布局相同。文字和运行时关联均由业务样例提供，测试不设置任何标识。
        for (index, item) in labels.enumerated() {
            let label = item.label
            label.frame = CGRect(x: 24, y: page.bounds.midY - 84 + CGFloat(index) * 100,
                                 width: page.bounds.width - 48, height: 68)
            label.autoresizingMask = [.flexibleWidth, .flexibleTopMargin, .flexibleBottomMargin]
            label.textAlignment = .center
            label.font = .systemFont(ofSize: 24, weight: .semibold)
            label.backgroundColor = .secondarySystemBackground
            page.addSubview(label)
        }
        let frame = try await capture(host)
        let store = LoopStore.shared
        var targets = [String: LLElement]()
        for (note, title, label) in labels {
            let text = title + (first ? " v1" : " v2")
            try check(label.text == text && label.accessibilityIdentifier == nil,
                      "\(title) 保留业务文案且未写入无障碍标识")
            let rect = label.convert(label.bounds, to: host)
            guard let binding = loopLabCreation(label), let hit = frame.targets(around: rect)?.first else {
                throw Failure(reason: "\(title) 未绑定创建锚点或未命中选区")
            }
            try check(hit.framework == .uikit && hit.identityKind == .creation && !hit.isAmbiguous &&
                      hit.label == text && hit.site == binding.site && hit.identifier == binding.identifier &&
                      hit.identifier.hasPrefix("ll\(note)."), "\(title) 选区保留唯一的创建位置与结构键")
            targets[note] = hit
            if first {
                let mark = LoopMark(points: [rect.origin, CGPoint(x: rect.maxX, y: rect.maxY)], freehand: false)
                let result = try await store.save(frame, mark: mark, note: note, kind: "fix", sendNow: true)
                try check(result == .submitted, "\(title) 修复票据已提交")
            }
        }
        let records = try await store.all()
        try check(records.count == 2 && Set(records.map { $0.ticket.note }) == Set(targets.keys) &&
                  records.allSatisfy { $0.ticket.installID == LoopBuild.original && $0.ticket.sent &&
                      $0.ticket.kind == "fix" && $0.state == (first ? "sent" : "waiting") },
                  "按原安装号回读两条已提交的修复票据")
        for item in records {
            let ticket = item.ticket
            guard let old = ticket.elements?.first, let site = old.site, let now = targets[ticket.note],
                  let found = frame.reidentified(ticket) else {
                throw Failure(reason: "\(ticket.note) 未能从原票据重新识别目标")
            }
            let expectedSite = first ? site == now.site : site != now.site
            try check(old.framework == .uikit && old.identityKind == .creation && old.ambiguous == false &&
                      old.identifier == now.identifier && found.site == now.site && found.label == now.label && expectedSite,
                      ticket.note + (first ? " 原票据能重新定位当前声明" : " 覆盖安装后结构键不变并命中新位置"))
        }
        guard !first else { return }
        let automatic = try await store.saveAfter(frame, for: records)
        let waiting = try await store.all()
        try check(!automatic && waiting.count == 2 && waiting.allSatisfy {
            $0.round?.installID == LoopBuild.id && $0.round?.number == 1 && $0.round?.result == "fixed" &&
            $0.captureProblem?.contains("创建标记") == true
        }, "两个创建标记均拒绝自动复拍并提示核对实例")
        try await confirm(waiting, in: host, targets: targets)
    }

    private func capture(_ host: UIWindow) async throws -> LoopCapture {
        for _ in 0..<60 {
            try await Task.sleep(nanoseconds: 40_000_000)
            host.layoutIfNeeded()
            if host.isKeyWindow, let frame = LoopCapture.capture(host) { return frame }
        }
        throw Failure(reason: "未能采集前台业务窗口")
    }

    private func tap(_ key: String, in inbox: LoopInbox) throws {
        guard let window = inbox.window, inbox.isUserInteractionEnabled else {
            throw Failure(reason: "收件箱尚不可交互 " + key)
        }
        window.layoutIfNeeded()
        var views: [UIView] = [inbox]
        while let view = views.popLast() {
            if let button = view as? UIButton, button.accessibilityIdentifier == "loop." + key,
               button.isEnabled, !button.isHidden {
                button.sendActions(for: .touchUpInside)
                return
            }
            views.append(contentsOf: view.subviews)
        }
        throw Failure(reason: "未找到可用按钮 " + key)
    }

    private struct Proof: Decodable {
        let id, installID, identifier, site: String
        let number: Int
        let manual: Bool
    }

    private func confirm(_ records: [LoopRecord], in host: UIWindow, targets: [String: LLElement]) async throws {
        guard let scene = host.windowScene else { throw Failure(reason: "业务窗口已离开场景") }
        // 与宿主一样把收件箱放在单独的工具窗口。点击复拍时重新采集业务窗口。
        let overlay = UIWindow(windowScene: scene)
        overlay.windowLevel = .alert + 1
        let controller = UIViewController()
        overlay.rootViewController = controller
        let inbox = LoopInbox(frame: host.bounds)
        controller.view.loopPin(inbox)
        inbox.recapture = { LoopCapture.capture(host) }
        inbox.update(records)
        overlay.makeKeyAndVisible()
        defer {
            overlay.isHidden = true
            host.makeKey()
        }

        let store = LoopStore.shared
        let out = try await store.prepare().appendingPathComponent("out")
        for (index, item) in records.enumerated() {
            let ticket = item.ticket
            let prefix = out.appendingPathComponent(ticket.id + ".1")
            try tap("item.\(index)", in: inbox)
            try tap("recapture", in: inbox)
            let pending = await store.needsCapture([item])
            try check(inbox.isPreviewing && pending, "\(ticket.note) 打开预览仍未提交复拍")
            try tap("confirmCapture", in: inbox)
            for _ in 0..<250 {
                if !inbox.isPreviewing && inbox.isUserInteractionEnabled { break }
                try await Task.sleep(nanoseconds: 20_000_000)
            }
            guard !inbox.isPreviewing, inbox.isUserInteractionEnabled else {
                throw Failure(reason: "\(ticket.note) 保存复拍超时")
            }
            let after = await store.image(ticket.id, round: 1)
            let data = try Data(contentsOf: prefix.appendingPathExtension("match.json"))
            let proof = try JSONDecoder().decode(Proof.self, from: data)
            try check(after?.cgImage != nil && proof.manual && proof.id == ticket.id &&
                      proof.number == 1 && proof.installID == LoopBuild.id &&
                      proof.site == targets[ticket.note]?.site && proof.identifier == targets[ticket.note]?.identifier &&
                      !FileManager.default.fileExists(atPath: prefix.appendingPathExtension("decision.json").path),
                      "\(ticket.note) 手动确认生成新版截图和匹配证明，未代替用户验收")
            try tap("back", in: inbox)
        }
    }
}
