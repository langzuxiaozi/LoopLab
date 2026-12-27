import AppKit
import Foundation

// 宿主不向模型暴露任何“已确认”参数。只允许用户在独立的本地 AppKit 面板作最终决定。
// 文案通过标准输入传递，避免把私人备注写入进程参数，退出或超时都按拒绝处理。
@main
struct Confirm {
    @MainActor
    static func main() {
        guard let message = String(data: FileHandle.standardInput.readDataToEndOfFile(), encoding: .utf8),
              !message.isEmpty, message.utf8.count <= 32768 else { return }
        let application = NSApplication.shared
        application.setActivationPolicy(.accessory)
        let dialog = NSAlert()
        dialog.messageText = "LoopLab · 请本人确认"
        dialog.informativeText = message
        dialog.addButton(withTitle: "取消")
        dialog.addButton(withTitle: "确认操作")
        application.activate()
        if dialog.runModal() == .alertSecondButtonReturn { print("confirmed") }
    }
}
