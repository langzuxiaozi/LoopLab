#if DEBUG && LOOPLAB_TARGET_SCOPE
import UIKit

/// 只在拥有本次标记的真实视图上关联当前标识。单元格复用后标识不同就拒绝旧标记。
private var bindingKey: UInt8 = 0
private final class LLBinding {
    let site: String
    let identifier: String
    init(_ site: String, _ identifier: String) {
        self.site = site
        self.identifier = identifier
    }
}

@_cdecl("LoopLabBindView")
public func loopLabBindView(_ ptr: UnsafeRawPointer?, _ text: UnsafePointer<CChar>?) {
    // 临时映射的 Objective-C 代码可以先于浮窗调用此入口，必须独立检查运行系统。
    guard #available(iOS 17.0, *) else { return }
    guard Thread.isMainThread, let ptr, let text else { return }
    MainActor.assumeIsolated {
        guard let view = Unmanaged<AnyObject>.fromOpaque(ptr).takeUnretainedValue() as? UIView,
              let identifier = view.accessibilityIdentifier, !identifier.isEmpty, identifier.utf8.count <= 160 else { return }
        objc_setAssociatedObject(view, &bindingKey, LLBinding(String(cString: text), identifier),
                                 .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
    }
}

@MainActor
func loopLabSite(_ view: UIView) -> String? {
    guard let binding = objc_getAssociatedObject(view, &bindingKey) as? LLBinding,
          view.accessibilityIdentifier == binding.identifier else { return nil }
    return binding.site
}
/// 独立于业务 accessibilityIdentifier 的创建锚点。只保留 site 和结构键，不持有 view。
private var creationKey: UInt8 = 0

@_cdecl("LoopLabBindCreation")
public func loopLabBindCreation(_ ptr: UnsafeRawPointer?, _ text: UnsafePointer<CChar>?,
                                _ identity: UnsafePointer<CChar>?) {
    guard #available(iOS 17.0, *) else { return }
    guard Thread.isMainThread, let ptr, let text, let identity else { return }
    MainActor.assumeIsolated {
        guard let view = Unmanaged<AnyObject>.fromOpaque(ptr).takeUnretainedValue() as? UIView else { return }
        let site = String(cString: text), key = String(cString: identity)
        guard site.range(of: #"\A[0-9a-f]{16}\z"#, options: .regularExpression) != nil,
              key.range(of: #"\Allobjc\.[a-p]{20}\z"#, options: .regularExpression) != nil else { return }
        guard objc_getAssociatedObject(view, &creationKey) == nil else { return }
        objc_setAssociatedObject(view, &creationKey, LLBinding(site, key),
                                 .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
    }
}

// Swift 宿主和标注模块分别编译，双方声明均使用 Swift ABI。
@_silgen_name("LoopLabSwiftCreation")
public func loopLabSwiftCreation(_ object: AnyObject, _ site: String, _ key: String) {
    guard #available(iOS 17.0, *), Thread.isMainThread else { return }
    MainActor.assumeIsolated {
        guard let view = object as? UIView,
              site.range(of: #"\A[0-9a-f]{16}\z"#, options: .regularExpression) != nil,
              key.range(of: #"\Allswift\.[a-p]{20}\z"#, options: .regularExpression) != nil else { return }
        guard objc_getAssociatedObject(view, &creationKey) == nil else { return }
        objc_setAssociatedObject(view, &creationKey, LLBinding(site, key),
                                 .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
    }
}

/// 业务 ID 优先。不把内部结构键写入 UIView，避免改变 UI 自动化和无障碍行为。
@MainActor
func loopLabCreation(_ view: UIView) -> (site: String, identifier: String)? {
    guard view.accessibilityIdentifier?.isEmpty != false,
          let info = objc_getAssociatedObject(view, &creationKey) as? LLBinding else { return nil }
    return (info.site, info.identifier)
}
#endif
