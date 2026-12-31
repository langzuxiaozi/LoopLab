import UIKit

// 与标注模块分开编译。模拟器必须能链接并实际执行映射器添加的绑定调用。
@MainActor
@_silgen_name("LLMakeSwiftLabel")
public func makeSwiftLabel() -> UILabel {
    let title = UILabel()
    title.text = "Swift v1"
    return title
}
