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
    // assumeIsolated 只检查隔离条件，不会调度到主线程。OC 宏传来的指针只在调用期间借用，
    // 不能捕获它异步补绑，也不能用 takeRetainedValue 消耗调用方持有的引用。
    guard Thread.isMainThread, let ptr, let text else { return }
    MainActor.assumeIsolated {
        guard let view = Unmanaged<AnyObject>.fromOpaque(ptr).takeUnretainedValue() as? UIView,
              let identifier = view.accessibilityIdentifier, !identifier.isEmpty, identifier.utf8.count <= 160 else { return }
        // 视图持有 LLBinding，记录只保存字符串。视图释放时 Runtime 一并释放关联，
        // 无需维护按裸指针索引的全局表，也避免地址复用时读到旧对象的来源。
        objc_setAssociatedObject(view, &bindingKey, LLBinding(String(cString: text), identifier),
                                 .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
    }
}

@MainActor
func loopLabSite(_ view: UIView) -> String? {
    // Runtime 用对象和键地址共同查找关联值。bindingKey 与 creationKey 即使都存 0，
    // 地址也不同，同一个 UIView 能分别记住最近绑定的业务 ID 和首次记录的创建位置。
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
        // OC 和 Swift 入口共用 creationKey。即使工厂再次返回缓存对象，后续拿到该对象的
        // 调用点也不能覆盖最初的创建处。两个入口都在主线程同步完成检查和写入。
        guard objc_getAssociatedObject(view, &creationKey) == nil else { return }
        objc_setAssociatedObject(view, &creationKey, LLBinding(site, key),
                                 .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
    }
}

// Swift 宿主和标注模块分别编译，双方声明均使用 Swift ABI。
// @_silgen_name 指定符号名。参数类型和顺序要与 Tools/UIKitMarker.swift 保持一致，
// 尤其两个 String 是 Swift 值，不能按上面 OC 入口的 C 字符串指针传递。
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
    // 常见顺序是初始化时绑定创建处，配置单元格时才设置业务 ID。
    // 在采集这一刻检查 ID，后赋的商品标识才有机会覆盖通用的单元格模板。
    guard view.accessibilityIdentifier?.isEmpty != false,
          let info = objc_getAssociatedObject(view, &creationKey) as? LLBinding else { return nil }
    return (info.site, info.identifier)
}
#endif
