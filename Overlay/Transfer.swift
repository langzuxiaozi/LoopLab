#if DEBUG && LOOPLAB_TARGET_SCOPE
import Foundation
import CryptoKit

/// 只由 LoopStore actor 持有。传输清单是提交点，Mac 看不到正在写入的一组附件。
struct LoopTransfer {
    private struct File: Encodable {
        let size: Int
        let sha256: String

        init(_ url: URL) throws {
            // 按块处理大图和业务动态库。摘要计算的额外内存与 App、历史截图总大小无关。
            let handle = try FileHandle(forReadingFrom: url)
            defer { try? handle.close() }
            var hash = SHA256()
            var count = 0
            while let chunk = try handle.read(upToCount: 256 * 1024), !chunk.isEmpty {
                hash.update(data: chunk)
                count += chunk.count
            }
            size = count
            sha256 = hash.finalize().map { String(format: "%02x", $0) }.joined()
        }
    }

    private struct Manifest: Encodable {
        let build: String
        let identity: [String: String]
        let files: [String: File]
    }

    private var identity = [String: String]()
    private var cache = [String: (Date, Int, File)]()
    private(set) var pending = true

    mutating func publish(_ root: URL) throws {
        pending = true
        let fm = FileManager.default
        if identity.isEmpty {
            guard let exe = Bundle.main.executableURL else { throw CocoaError(.fileReadUnknown) }
            // 同时覆盖 Xcode 调试启动壳、业务代码及签名资源清单。只读取当前应用自身。
            var proof = ["main": try File(exe).sha256]
            let debug = exe.appendingPathExtension("debug.dylib")
            if fm.fileExists(atPath: debug.path) { proof["debug"] = try File(debug).sha256 }
            let seal = Bundle.main.bundleURL.appendingPathComponent("_CodeSignature/CodeResources")
            if fm.fileExists(atPath: seal.path) { proof["resources"] = try File(seal).sha256 }
            identity = proof
        }
        let keys: Set<URLResourceKey> = [.isRegularFileKey, .isSymbolicLinkKey, .contentModificationDateKey, .fileSizeKey]
        let out = root.appendingPathComponent("out")
        // 每轮从空表开始，旧缓存只用于复用未变文件的摘要。
        // 直接沿用旧表会把已删除的截图继续列入清单，Mac 会反复请求不存在的附件。
        var next = [String: (Date, Int, File)]()
        for url in try fm.contentsOfDirectory(at: out, includingPropertiesForKeys: Array(keys), options: .skipsHiddenFiles) {
            let attributes = try url.resourceValues(forKeys: keys)
            guard attributes.isRegularFile == true, attributes.isSymbolicLink != true,
                  let time = attributes.contentModificationDate, let size = attributes.fileSize else { continue }
            let name = url.lastPathComponent
            if let hit = cache[name], hit.0 == time, hit.1 == size {
                next[name] = hit
            } else {
                next[name] = (time, size, try File(url))
            }
        }
        // 原子替换只保证读者看到一份完整清单，无法冻结 Mac 随后要取的附件。
        // Tools/transfer.py 在下载后还要比对长度和摘要，防止两次发布的文件混成一批。
        let payload = Manifest(build: LoopBuild.id, identity: identity, files: next.mapValues { $0.2 })
        try JSONEncoder().encode(payload).write(to: root.appendingPathComponent("sync.json"), options: .atomic)
        cache = next
        pending = false
    }
}
#endif
