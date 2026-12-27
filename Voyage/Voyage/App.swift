import UIKit
import SwiftUI

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {
    // 每个前台场景维护独立的页面状态，避免多窗口切换互相覆盖。
    func application(_ application: UIApplication,
                     configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let config = UISceneConfiguration(name: "Journey", sessionRole: session.role)
        config.delegateClass = SceneDelegate.self
        return config
    }
}

final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession,
               options connectionOptions: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let window = UIWindow(windowScene: scene)
        window.rootViewController = JournalViewController()
        self.window = window
        window.makeKeyAndVisible()
    }
}

/// UIKit 负责窗口与控制器生命周期，SwiftUI 承载行程内容和交互。
final class JournalViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        let journal = UIHostingController(rootView: JournalView())
        addChild(journal)
        journal.view.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(journal.view)
        NSLayoutConstraint.activate([
            journal.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            journal.view.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            journal.view.topAnchor.constraint(equalTo: view.topAnchor),
            journal.view.bottomAnchor.constraint(equalTo: view.bottomAnchor)
        ])
        journal.didMove(toParent: self)
    }
}
