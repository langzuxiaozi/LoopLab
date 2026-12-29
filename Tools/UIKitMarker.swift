// 仅附加到宿主的虚拟文件。与独立编译的 LoopLabMarkup 使用同一工具链和 Swift 调用约定。
@_silgen_name("LoopLabSwiftCreation")
private func __llBindSwiftCreation(_ object: AnyObject, _ site: String, _ key: String)

private func __llUIKitCreation<T>(_ value: T, _ site: String, _ key: String) -> T {
    if let view = value as? UIKit.UIView {
        __llBindSwiftCreation(view, site, key)
    }
    return value
}
