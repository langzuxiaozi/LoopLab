import SwiftUI

/// 此应用使用系统默认的 SwiftUI 生命周期。
@main
struct WestHarbor: App {
    var body: some Scene {
        // 两个 App 都提供可映射的 SwiftUI 标识，以便从最终产物验证作用域。
        WindowGroup { Text("Harbor West").accessibilityIdentifier("harbor.west") }
    }
}
