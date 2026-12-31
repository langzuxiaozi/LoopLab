import Foundation

// 仅通过标准输入输出交换一组 JSON，不读真实设备或用户工作台。
@main
struct ProtocolChecks: Codable {
    var ticket: LLTicket
    let report: LLReport
    var decision: LLDecision
    var stages: [String: [String]]?

    static func main() throws {
        let input = FileHandle.standardInput.readDataToEndOfFile()
        var sample = try JSONDecoder().decode(Self.self, from: input)
        sample.check()
        FileHandle.standardOutput.write(try JSONEncoder().encode(sample))
    }

    mutating func check() {
        let all = LLTicketStage.allCases
        stages = ["states": all.filter { $0 != .unknown }.map(\.rawValue),
                  "busy": all.filter(\.inProgress).map(\.rawValue),
                  "terminal": all.filter(\.terminal).map(\.rawValue),
                  "reviewable": all.filter(\.canReview).map(\.rawValue)]
        guard let send = report.currentSend, let round = report.rounds.last, let old = ticket.elements?.first else {
            preconditionFailure("缺少本轮批次或原始票据")
        }
        let summary = LLBatchProgress(id: send, entries: [(ticket, report)])
        precondition(summary.total == 1 && summary.accepted == 0 && summary.ready == 0 && report.capturedRounds.isEmpty)
        precondition(old.identityKind == nil && old.isCreation && old.isAmbiguous)
        if report.state == "waiting" {
            precondition(summary.waiting == 1 && summary.unverified == 0)
            precondition(decision.installID == nil && decision.action == "accept")
            // 同一个标识字符串可以来自创建锚点或业务 ID。刻意使用相同展示文字，
            // 只有独立的结构字段能表达二者的差别。每一项都由生产 Codable 生成 JSON。
            let key = "llswift.abcdefghijklmnopabcd"
            ticket.elements = [
                old,
                LLElement(identifier: key, label: "", role: "Price", rect: old.rect, site: old.site,
                          framework: .uikit, identityKind: .creation, ambiguous: false),
                LLElement(identifier: key, label: "", role: "Price", rect: old.rect, site: nil,
                          framework: .uikit, identityKind: .business, ambiguous: true),
                LLElement(identifier: "ll6.Text.abcdefghijklmnop", label: "", role: "Title", rect: old.rect,
                          site: old.site, framework: .swiftui, identityKind: .inferred, ambiguous: false),
                LLElement(identifier: "", label: "价格", role: "UILabel", rect: old.rect, site: nil,
                          framework: .uikit, identityKind: LLElement.IdentityKind.none, ambiguous: false)
            ]
            decision = LLDecision(id: ticket.id, number: round.number, action: "abandon",
                                  comment: "", installID: round.installID)
        } else {
            precondition(report.state == "unverified" && summary.waiting == 0 && summary.unverified == 1)
            precondition(decision.installID == round.installID && decision.action == "abandon")
            precondition(ticket.elements?.map(\.isCreation) == [true, true, false, false, false])
            precondition(ticket.elements?.map(\.isAmbiguous) == [true, false, true, false, false])
        }
    }
}
