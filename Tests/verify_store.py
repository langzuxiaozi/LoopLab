"""用临时目录和 Swift 执行手机票据归属及整批发送检查，无需模拟器。"""
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Tools"))
import common
import target


def verify():
    with tempfile.TemporaryDirectory(prefix="LoopLab Store ") as folder:
        work = Path(folder).resolve()
        old, current = common.identifier(), common.identifier()
        config = dict(platform="device", device="fixture", bundle="dev.same")
        common.save(work / "receipts" / (old + ".json"), dict(id=old, target="fixture", bundle="dev.same"))
        # 只生成实际 LoopBuild，不运行安装或工程构建。Swift 检查读取同一份生成文件。
        with patch.object(target, "command", side_effect=["fixture", StopIteration]), \
                patch.object(target, "settings", return_value={"FULL_PRODUCT_NAME": "Fixture.app",
                                                               "IPHONEOS_DEPLOYMENT_TARGET": "15.0"}), \
                patch.object(target.instrument, "profile", return_value=None):
            try:
                target.compile_overlay(config, work, current, "Fixture.app")
            except StopIteration:
                pass

        # 将 Store 中不依赖 UIKit 的读写入口原样提取。替换应用容器入口，
        # 保证即便测试失败，读写也不离开临时根目录。
        source = (ROOT / "Overlay/Store.swift").read_text()
        start = source.index("struct LoopRecord {")
        prepare = source.index("    @discardableResult\n    func prepare()")
        read = source.index("    private func read<")
        save = source.index("    func save(_ capture:")
        send = source.index("    func send(ids:")
        images = source.index("    private func imageURL(")
        if not start < prepare < read < save < send < images:
            raise RuntimeError("手机存储代码结构已变化，请核对测试边界")
        # 只在测试副本中把发送清单的输出目录改成不存在的子目录，令真实原子写入失败。
        # 原始票据仍写入可用目录，便于验证此时应保留草稿且可原地重试。
        storage = source[read:source.rindex("#endif")]
        destination = "let file = out.appendingPathComponent("
        if storage.count(destination) != 1:
            raise RuntimeError("发送清单的写入位置发生变化，请核对故障注入点")
        storage = storage.replace(destination, '''
        let offline = FileManager.default.fileExists(atPath: out.appendingPathComponent("fail-send").path)
        let file = (offline ? out.appendingPathComponent("missing") : out).appendingPathComponent(''')
        checks = work / "Checks.swift"
        # 保留已初始化后的 prepare 重试分支，只替换首次创建 App 沙盒的代码。
        container = source.index("        let fm = FileManager.default", prepare, read)
        checks.write_text("import Foundation\n" + CAPTURE + source[start:container] +
                          'let dir = URL(fileURLWithPath: CommandLine.arguments[1]); root = dir; return dir }\n' +
                          storage + TEST)
        binary = work / "StoreChecks"
        compiler = ["xcrun", "--sdk", "macosx", "swiftc"] if sys.platform == "darwin" else ["swiftc"]
        subprocess.run([*compiler, "-swift-version", "5", "-DLOOPLAB_TARGET_SCOPE",
                        "-parse-as-library", "-warnings-as-errors", "-module-cache-path", work / "Modules",
                        ROOT / "Shared/Wire.swift", work / "LoopBuild.swift", checks, "-o", binary],
                       check=True, timeout=120, cwd=work)
        (work / "out").mkdir()
        (work / "in").mkdir()
        subprocess.run([binary, work, old], cwd=work, check=True, timeout=20)


# 仅用固定几何和内存字节代替 UIKit 截图。保存、单条提交、读取与批量发送均使用生产 actor。
CAPTURE = r'''
#if canImport(CoreGraphics)
import CoreGraphics
#endif

struct LoopMark { let bounds = CGRect(x: 1, y: 2, width: 10, height: 10) }
struct UIImage {
    let size = CGSize(width: 100, height: 100)
    init() {}
    init?(contentsOfFile path: String) {
        guard FileManager.default.fileExists(atPath: path) else { return nil }
    }
    func pngData() -> Data? { Data([4]) }
}
enum LoopLaunch {
    static let id = UUID().uuidString
    static let browse: String? = nil
    static let viewport: String? = nil
}
// 记录生产 actor 每次实际发布的文件名。校验摘要和 UIKit 图像解码由独立集成测试覆盖。
struct LoopTransfer {
    var pending = false
    mutating func publish(_ dir: URL) throws {
        pending = true
        let files = try FileManager.default.contentsOfDirectory(atPath: dir.appendingPathComponent("out").path)
        try JSONEncoder().encode(files).write(to: dir.appendingPathComponent("published.json"), options: .atomic)
        pending = false
    }
}
struct LoopCapture {
    let image = UIImage()
    let screen = "Fixture"
    let browse: String? = nil
    let viewport: LLViewport? = nil
    func context(around rect: CGRect) -> String { "" }
    var elements: [LLElement]? = nil
    struct Reflow: Encodable {}
    struct Assessment {
        var problem: String?
        var manualOnly = false
        var reflow: Reflow?
    }
    func assess(before: UIImage, ticket: LLTicket) -> Assessment { Assessment() }
    func reidentified(_ ticket: LLTicket) -> LLElement? { ticket.elements?.first }
    func targets(around rect: CGRect) -> [LLElement]? { elements }
    func attachments(for mark: LoopMark) -> (base: Data, marked: Data, crop: Data)? {
        (Data([1]), Data([2]), Data([3]))
    }
}
'''

TEST = r'''
@main
struct Checks {
    static func main() async throws {
        let store = LoopStore.shared
        let out = try await store.prepare().appendingPathComponent("out")
        func add(_ install: String) throws -> String {
            let id = UUID().uuidString
            let ticket = LLTicket(id: id, note: "测试", kind: "fix", created: 0, sent: false,
                                  installID: install, screen: "Guide", context: "", rect: [0, 0, 1, 1])
            try JSONEncoder().encode(ticket).write(to: out.appendingPathComponent(id + ".json"))
            return id
        }
        let old = try add(CommandLine.arguments[2])
        let current = try add(LoopBuild.id)
        let foreign = try add(UUID().uuidString)
        let file = out.appendingPathComponent(foreign + ".json")
        let original = try Data(contentsOf: file)
        let before = try await store.all()
        precondition(Set(before.map { $0.ticket.id }) == [current, old])
        do {
            try await store.send(ids: [current, foreign])
            preconditionFailure("不能发送混入其他来源的草稿")
        } catch LoopStore.Failure.changed {}
        let rejected = try await store.all()
        precondition(rejected.allSatisfy { $0.state == "draft" })
        try await store.send(ids: [current, old])
        let sent = try await store.all()
        precondition(sent.count == 2 && sent.allSatisfy { $0.state == "sent" })
        let retained = try Data(contentsOf: file)
        precondition(retained == original)
        // 只删除匹配安装来源的草稿。已批量发送的票据即使 Mac 仍显示草稿，也必须保留。
        let incoming = out.deletingLastPathComponent().appendingPathComponent("in")
        func discard(_ id: String, source: String) async throws -> Bool {
            let report = LLReport(id: id, state: "draft", message: "", rounds: [])
            try JSONEncoder().encode(report).write(to: incoming.appendingPathComponent(id + ".json"))
            let request = ["id": id, "source": source, "build": LoopBuild.id]
            try JSONEncoder().encode(request).write(to: incoming.appendingPathComponent("discard-draft.json"))
            return try await store.all().contains { $0.ticket.id == id }
        }
        let draft = try add(LoopBuild.id)
        let kept = try await discard(current, source: LoopBuild.id)
        let stale = try await discard(draft, source: CommandLine.arguments[2])
        let removed = try await discard(draft, source: LoopBuild.id)
        precondition(kept && stale && !removed)
        // 先存两条草稿再立即发送一个问题。只允许新问题出现在单条清单中。
        let capture = LoopCapture(), mark = LoopMark()
        for note in ["第一条", "第二条"] {
            let result = try await store.save(capture, mark: mark, note: note, kind: "fix")
            precondition(result == .draft)
        }
        let outcome = try await store.save(capture, mark: mark, note: "仅提问", kind: "ask", sendNow: true)
        precondition(outcome == .submitted)
        let records = try await store.all()
        let drafts = records.filter { $0.state == "draft" }.map { $0.ticket.id }
        let immediate = records.filter { $0.ticket.note == "仅提问" }
        precondition(drafts.count == 2 && immediate.count == 1)
        precondition(immediate[0].state == "sent" && immediate[0].ticket.kind == "ask")
        do {
            try await store.send(ids: [immediate[0].ticket.id])
            preconditionFailure("不能重复发送已提交的标注")
        } catch LoopStore.Failure.changed {}
        try await store.send(ids: drafts)
        struct Group: Decodable { let ids: [String] }
        let groups = try FileManager.default.contentsOfDirectory(at: out, includingPropertiesForKeys: nil)
            .filter { $0.lastPathComponent.hasSuffix(".send.json") }
            .map { try JSONDecoder().decode(Group.self, from: Data(contentsOf: $0)).ids }
        precondition(groups.count == 3 && groups.contains([immediate[0].ticket.id]) && groups.contains(drafts))
        print("立即发送只提交本条，原有两条草稿仍可独立合批，已发送项目不能重复提交。")
        let marker = out.appendingPathComponent("fail-send")
        try Data().write(to: marker)
        let failed = try await store.save(capture, mark: mark, note: "改黄色", kind: "fix", sendNow: true)
        precondition(failed == .sendFailed)
        let retry = try await store.all().filter { $0.state == "draft" }
        precondition(retry.count == 1 && retry[0].ticket.note == "改黄色")
        try FileManager.default.removeItem(at: marker)
        try await store.send(ids: [retry[0].ticket.id])
        let retried = try await store.all().filter { $0.ticket.note == "改黄色" }
        precondition(retried.count == 1 && retried[0].state == "sent" && retried[0].ticket.id == retry[0].ticket.id)
        // 手机发出批量意图后，收到 Mac 新版本才能继续操作。过期清理不触碰另一条记录。
        let first = try add(LoopBuild.id)
        let second = try add(LoopBuild.id)
        let pair = try await store.all().filter { [first,second].contains($0.ticket.id) }
        try await store.recycle(LLTrashRequest(restore: false, entries: pair.map { $0.entry }))
        let pending = try await store.all().filter { $0.trashPending }
        precondition(pending.count == 2)
        do {
            try await store.send(ids: [first])
            preconditionFailure("不能发送等待删除确认的记录")
        } catch LoopStore.Failure.changed {}
        for id in [first,second] {
            var report = LLReport(id: id, state: "draft", message: "", rounds: [])
            report.deletedAt = 100
            report.trashVersion = 1
            try JSONEncoder().encode(report).write(to: incoming.appendingPathComponent(id + ".json"))
        }
        let deleted = try await store.all().filter { $0.deleted }
        precondition(deleted.count == 2 && !deleted[0].trashPending)
        try await store.recycle(LLTrashRequest(restore: true, entries: deleted.filter { $0.ticket.id == first }.map { $0.entry }))
        var restored = LLReport(id: first, state: "draft", message: "", rounds: [])
        restored.trashVersion = 2
        try JSONEncoder().encode(restored).write(to: incoming.appendingPathComponent(first + ".json"))
        var expired = LLReport(id: second, state: "purged", message: "", rounds: [])
        expired.purgeSource = LoopBuild.id
        try JSONEncoder().encode(expired).write(to: incoming.appendingPathComponent(second + ".json"))
        let final = try await store.all()
        precondition(final.contains { $0.ticket.id == first && $0.state == "draft" })
        precondition(!FileManager.default.fileExists(atPath: out.appendingPathComponent(second + ".json").path))
        print("批量删除、待确认拦截、单条恢复和到期清理通过。")
        // 使用真实存储逻辑与临时收发目录，模拟 Mac 依次确认撤销、重发、停止。
        let submitted = retried[0]
        let id = submitted.ticket.id
        let path = incoming.appendingPathComponent(id + ".json")
        func publish(_ state: String, _ version: Int, run: String? = nil) throws {
            let report = LLReport(id: id, state: state, message: "", rounds: [], trashVersion: version, operationID: run)
            try JSONEncoder().encode(report).write(to: path, options: .atomic)
        }
        func latest() async throws -> LoopRecord {
            let all = try await store.all()
            guard let item = all.first(where: { $0.ticket.id == id }) else { preconditionFailure() }
            return item
        }
        try await store.recycle(LLTrashRequest(restore: false, entries: [submitted.entry], action: .withdraw))
        let queued = try await latest()
        precondition(queued.trashPending)
        try publish("withdrawn", 1)
        let withdrawn = try await latest()
        precondition(withdrawn.state == "withdrawn" && withdrawn.entry.editable)
        try await store.recycle(LLTrashRequest(restore: false, entries: [withdrawn.entry], action: .resend))
        let run = UUID().uuidString
        try publish("working", 2, run: run)
        let working = try await latest()
        precondition(working.entry.runID == run && !working.entry.editable)
        do {
            try await store.recycle(LLTrashRequest(restore: false, entries: [working.entry]))
            preconditionFailure("不能直接删除已领取标注")
        } catch LoopStore.Failure.changed {}
        try await store.recycle(LLTrashRequest(restore: false, entries: [working.entry], action: .stop))
        try publish("stopping", 3, run: run)
        let stopping = try await latest()
        precondition(!stopping.trashPending && !stopping.entry.editable)
        try publish("stopped", 4)
        let stopped = try await latest()
        try await store.recycle(LLTrashRequest(restore: false, entries: [stopped.entry]))
        let deleting = try await latest()
        precondition(deleting.trashPending)
        print("真机存储协议的撤销、重新发送、停止确认与删除校验通过。")
        print("发送清单写入失败后原草稿保留，重试沿用同一标注。")
        print("指定草稿清理通过，错签名来源和已发送票据均保留。")
        print("安装来源隔离通过，保留有效历史，跨工程整批拒绝，其他来源原始票据未变。")
        var duplicate = capture
        duplicate.elements = [LLElement(identifier: "shared", label: "", role: "UILabel", rect: [],
                                        site: nil, framework: .uikit, identityKind: .business, ambiguous: true)]
        let count = try await store.all().count
        do {
            _ = try await store.save(duplicate, mark: mark, note: "重复", kind: "fix", sendNow: true)
            preconditionFailure("重复主元素不能保存为修复")
        } catch LoopStore.Failure.mismatch { }
        let question = try await store.save(duplicate, mark: mark, note: "重复", kind: "ask", sendNow: true)
        let updated = try await store.all()
        precondition(question == .submitted && updated.count == count + 1)
        // 旧票据只含中文角色。新票据优先使用结构字段，换语言后仍然能识别。
        let legacy = LLElement(identifier: "id", label: "", role: "UIKit · 重复实例", rect: [], site: nil)
        let decoded = try JSONDecoder().decode(LLElement.self, from: JSONEncoder().encode(legacy))
        precondition(decoded.isCreation && decoded.isAmbiguous)
        let waitingID = try add(LoopBuild.id)
        let reportPath = incoming.appendingPathComponent(waitingID + ".json")
        let round = LLRound(number: 1, request: "", reply: "", installID: LoopBuild.id, result: "fixed")
        func update(_ state: String) throws {
            let report = LLReport(id: waitingID, state: state, message: "", rounds: [round])
            try JSONEncoder().encode(report).write(to: reportPath, options: .atomic)
        }
        try update("waiting")
        for (number, install) in [(1, UUID().uuidString), (2, LoopBuild.id)] {
            do {
                try await store.decide(LLDecision(id: waitingID, number: number, action: "abandon",
                                                  comment: "", installID: install))
                preconditionFailure("放弃复拍必须匹配本轮和安装")
            } catch LoopStore.Failure.changed { }
        }
        try await store.decide(LLDecision(id: waitingID, number: 1, action: "abandon", comment: "", installID: LoopBuild.id))
        let requested = try await store.all().first { $0.ticket.id == waitingID }
        precondition(requested?.state == "abandoning")
        try update("unverified")
        let finished = try await store.all().first { $0.ticket.id == waitingID }
        precondition(finished?.state == "unverified" && finished?.entry.editable == true &&
                     finished?.report?.capturedRounds.isEmpty == true)
        try update("review")
        let reviewed = try await store.all().first { $0.ticket.id == waitingID }
        precondition(reviewed?.state == "review" && reviewed?.decision == nil)
        print("重复实例提问、拒绝无效修复、跨包放弃保护、未验证终态及迟到意图处理通过。")
        // 真正向临时文件系统写入三条复拍。令 B 的证明目标为目录，写入失败后，
        // A 和 C 仍须一起发布。仅在第二次调用解除故障，再检查只需补传 B。
        let ids = try [add(LoopBuild.id), add(LoopBuild.id), add(LoopBuild.id)]
        for id in ids {
            let ticketURL = out.appendingPathComponent(id + ".json")
            var ticket = try JSONDecoder().decode(LLTicket.self, from: Data(contentsOf: ticketURL))
            ticket.browse = "v1.detail"
            try JSONEncoder().encode(ticket).write(to: ticketURL)
            try Data([1]).write(to: out.appendingPathComponent(id + ".base.png"))
            let pending = LLReport(id: id, state: "waiting", message: "", rounds: [round])
            try JSONEncoder().encode(pending).write(to: incoming.appendingPathComponent(id + ".json"))
        }
        let failAt = out.appendingPathComponent(ids[1] + ".1.match.json")
        let manifest = out.deletingLastPathComponent().appendingPathComponent("published.json")
        let fm = FileManager.default
        try fm.createDirectory(at: failAt, withIntermediateDirectories: false)
        let all = try await store.all()
        let ordered = ids.compactMap { id in all.first { $0.ticket.id == id } }
        let partial = try await store.saveAfter(capture, for: ordered)
        let published = try JSONDecoder().decode([String].self, from: Data(contentsOf: manifest))
        precondition(partial && published.contains(ids[0] + ".1.after.png") &&
                     !published.contains(ids[1] + ".1.after.png") && published.contains(ids[2] + ".1.after.png"))
        let issue = try await store.all().first { $0.ticket.id == ids[1] }
        precondition(issue?.captureProblem != nil)
        try fm.removeItem(at: failAt)
        // 同时模拟发布失败。B 的图片已提交，prepare 应当只重试发布清单。
        try fm.removeItem(at: manifest)
        try fm.createDirectory(at: manifest, withIntermediateDirectories: false)
        let recovered = try await store.saveAfter(capture, for: ordered)
        precondition(recovered)
        try fm.removeItem(at: manifest)
        let more = await store.needsCapture(ordered)
        let complete = try JSONDecoder().decode([String].self, from: Data(contentsOf: manifest))
        precondition(!more && ids.allSatisfy { complete.contains($0 + ".1.after.png") })
        let clear = try await store.all().first { $0.ticket.id == ids[1] }
        precondition(clear?.captureProblem == nil)
        print("批量复拍中途写入失败、成功项发布、单项补拍和清单重试通过。")
    }
}
'''


if __name__ == "__main__":
    verify()
