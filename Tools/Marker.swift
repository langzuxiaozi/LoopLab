// 仅附加到本次 Debug 编译的虚拟源文件末尾，不落入原文件或普通包。
// 使用系统 UIViewRepresentable，让控件的实际布局和裁剪范围由 SwiftUI 自己计算。
// 标记没有绘制或交互行为，也不作为第二个辅助功能节点参与 VoiceOver 导航。
import UIKit
// 此类型使用 ProposedViewSize。隔离整个定位视图，让最低部署版本为 iOS 15 的
// 业务文件也可编译，旧系统无需加载包含较新 SwiftUI API 的类型。
@available(iOS 17.0, *)
private struct __LL5Frame: SwiftUI.UIViewRepresentable {
    let tag: String

    func makeUIView(context: Context) -> UIView {
        let view = UIView()
        view.backgroundColor = .clear
        view.isUserInteractionEnabled = false
        view.accessibilityElementsHidden = true
        return view
    }

    func updateUIView(_ view: UIView, context: Context) {
        // 同一个列表单元格可被不同数据复用。每次更新时赋值，不能只在创建时记录标识。
        view.layer.name = tag
    }

    func sizeThatFits(_ proposal: SwiftUI.ProposedViewSize, uiView: UIView, context: Context) -> CGSize? {
        guard let width = proposal.width, let height = proposal.height,
              width.isFinite, height.isFinite else { return nil }
        return CGSize(width: max(0, width), height: max(0, height))
    }
}

private extension SwiftUI.View {
    func __ll5ID(_ site: String, _ identifier: String, file: String = #fileID) -> some SwiftUI.View {
        // 保留原有的可访问性标识，插值表达式只求值一次。只下发文件名，不泄露主机路径。
        self.accessibilityIdentifier(identifier).__ll6View(site, identifier, inferred: false, file: file)
    }

    /// 无显式标识的控件只给透明布局层附加内部结构键，不写业务 accessibilityIdentifier。
    /// 整条修饰链先求值，原文案、资源和点击闭包均不复制，也不额外参与标记计算。
    func __ll6View(_ site: String, _ identifier: String, inferred: Bool = true, file: String = #fileID) -> some SwiftUI.View {
        // 只让透明背景参与可用性分支，避免 ViewBuilder 对整个业务控件做类型擦除。
        // 旧系统的背景为空，__ll5ID 设置的原始 accessibilityIdentifier 仍然保留。
        self.background {
            if #available(iOS 17.0, *) {
                let name = file.split(separator: "/").last.map(String.init) ?? "Swift"
                // 标签版本独立于业务标识的命名，避免把恰好以 ll6. 开头的真实标识当作工具键。
                let prefix = inferred ? "LL6|" : "LL5|"
                let tag = prefix + String(site.prefix(16)) + "|" + name + ":" + String(site.dropFirst(16)) + "|" + identifier
                __LL5Frame(tag: String(tag)).allowsHitTesting(false).accessibilityHidden(true)
            }
        }
    }
}
