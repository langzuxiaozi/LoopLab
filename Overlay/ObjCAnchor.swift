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
#endif
