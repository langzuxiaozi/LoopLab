import SwiftUI
import OSLog
import IslandGoods

@main
final class MarketApp: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let configuration = UISceneConfiguration(name: "Market", sessionRole: session.role)
        configuration.delegateClass = MarketScene.self
        return configuration
    }
}

final class MarketScene: UIResponder, UIWindowSceneDelegate, UINavigationControllerDelegate {
    var window: UIWindow?
    private let navigation = UINavigationController()
    private let log = Logger(subsystem: Bundle.main.bundleIdentifier ?? "Market", category: "store")
    private let key = "MarketRoute"
    private let catalog = Goods.catalog

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let home = UIHostingController(rootView: Storefront { [weak self] in
            guard let self else { return }
            self.navigation.pushViewController(self.grid(), animated: true)
        })
        home.title = "首页"
        var stack: [UIViewController] = [home]
        // 仅可定位到目录内的商品。恢复时构造只读导航栈，不触发加入购物车、输入或结算。
        let prefix = "market-page="
        let address = ProcessInfo.processInfo.arguments.first(where: { $0.hasPrefix(prefix) })
            .map { String($0.dropFirst(prefix.count)) } ?? UserDefaults.standard.string(forKey: key) ?? "shop"
        if address == "shop.list" {
            stack.append(grid())
        } else if let item = catalog.first(where: { product in
            guard let sku = product["sku"] else { return false }
            return address == "shop.item." + sku || address == "shop.cart." + sku
        }) {
            stack.append(grid())
            stack.append(detail(item))
            if address.hasPrefix("shop.cart.") { stack.append(cart(item)) }
        }
        navigation.delegate = self
        navigation.setViewControllers(stack, animated: false)
        let window = UIWindow(windowScene: scene)
        window.rootViewController = navigation
        self.window = window
        window.makeKeyAndVisible()
    }

    private func grid() -> UIViewController {
        MarketGridController(items: catalog) { [weak self] sku in
            guard let self, let item = self.catalog.first(where: { $0["sku"] == sku }) else { return }
            self.navigation.pushViewController(self.detail(item), animated: true)
        }
    }
    private func detail(_ item: [String: String]) -> UIViewController {
        ProductController(product: item) { [weak self] in
            guard let self else { return }
            self.navigation.pushViewController(self.cart(item), animated: true)
        }
    }
    private func cart(_ item: [String: String]) -> UIViewController {
        let page = UIHostingController(rootView: Basket(product: item))
        page.title = "购物车"
        return page
    }
    func navigationController(_ nav: UINavigationController, willShow view: UIViewController, animated: Bool) {
        nav.setNavigationBarHidden(view === nav.viewControllers.first, animated: animated)
    }
    func navigationController(_ nav: UINavigationController, didShow view: UIViewController, animated: Bool) {
        // 以完成后的页面和业务 SKU 为准，侧滑取消或文字变更不改变当前商品。
        let route: String
        if let page = view as? ProductController {
            route = "shop.item." + page.sku
            log.notice("product_open")
        } else if view is MarketGridController {
            route = "shop.list"
            log.notice("list_open")
        } else if view is UIHostingController<Basket>, let product = nav.viewControllers.compactMap({ $0 as? ProductController }).last {
            route = "shop.cart." + product.sku
            log.notice("cart_open")
        } else {
            route = "shop"
            log.notice("home_open")
        }
        UserDefaults.standard.set(route, forKey: key)
    }
}
