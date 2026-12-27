import SeaCatalog
import SwiftUI
import OSLog

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let config = UISceneConfiguration(name: "Reader", sessionRole: session.role)
        config.delegateClass = SceneDelegate.self
        return config
    }
}

final class SceneDelegate: UIResponder, UIWindowSceneDelegate, UINavigationControllerDelegate {
    var window: UIWindow?
    private let navigation = UINavigationController()
    private let log = Logger(subsystem: Bundle.main.bundleIdentifier ?? "Bookshelf", category: "reading")
    private let routeKey = "ShelfRouteV1"

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let root = UIHostingController(rootView: Library { [weak self] book in
            self?.navigation.pushViewController(ReadingController(book: book.title, excerpt: book.excerpt), animated: true)
        })
        root.navigationItem.backButtonTitle = "书架"
        var stack: [UIViewController] = [root]
        // 路由只能定位到随包书目。明确指定书架时不能被上一次阅读记录覆盖。
        let prefix = "bookshelf-route="
        let route = ProcessInfo.processInfo.arguments.first { $0.hasPrefix(prefix) }
            .map { String($0.dropFirst(prefix.count)) } ?? UserDefaults.standard.string(forKey: routeKey)
        if let book = Book.shelf.first(where: { route == "library." + $0.id }) {
            stack.append(ReadingController(book: book.title, excerpt: book.excerpt))
        }
        navigation.delegate = self
        navigation.setViewControllers(stack, animated: false)
        let window = UIWindow(windowScene: scene)
        window.rootViewController = navigation
        self.window = window
        window.makeKeyAndVisible()
    }

    func navigationController(_ controller: UINavigationController, willShow view: UIViewController, animated: Bool) {
        controller.setNavigationBarHidden(view === controller.viewControllers.first, animated: animated)
    }

    func navigationController(_ controller: UINavigationController, didShow view: UIViewController, animated: Bool) {
        // 在过渡完成时才提交路由，取消侧滑返回时不会污染下次启动。
        if let detail = view as? ReadingController, let book = Book.shelf.first(where: { $0.title == detail.title }) {
            UserDefaults.standard.set("library." + book.id, forKey: routeKey)
            log.notice("detail_open")
        } else {
            UserDefaults.standard.set("library", forKey: routeKey)
            log.notice("library_open")
        }
    }
}
