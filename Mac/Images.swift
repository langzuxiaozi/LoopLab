import SwiftUI
import ImageIO

/// 只读本地截图。列表缩略图和对比区使用不同的解码上限，避免数十张原图同时解码。
/// ImageIO 的工作在主线程以外完成，SwiftUI 只接收已解码、不可变的 CGImage。
enum CaptureReader {
    static func read(_ url: URL, longestSide: Int) async -> CGImage? {
        guard url.isFileURL, longestSide > 0, !Task.isCancelled else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceShouldCache: false,
            kCGImageSourceTypeIdentifierHint: "public.png"
        ]
        guard let source = CGImageSourceCreateWithURL(url as CFURL, options as CFDictionary),
              let metadata = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let width = metadata[kCGImagePropertyPixelWidth] as? Int,
              let height = metadata[kCGImagePropertyPixelHeight] as? Int,
              (1...8192).contains(width), (1...8192).contains(height),
              !Task.isCancelled else { return nil }

        let downsample: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: min(longestSide, max(width, height))
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, downsample as CFDictionary)
    }
}

/// 图片只持有到对应的列表行离开视图为止。文件、接收版本或显示尺寸改变后，旧任务作废。
struct CaptureTile: View {
    let url: URL?
    var longestSide = 180
    var revision = 0
    @State private var image: CGImage?

    var body: some View {
        Group {
            if let image {
                Image(decorative: image, scale: 1)
                    .resizable()
                    .scaledToFit()
            } else {
                Image(systemName: "photo")
                    .foregroundStyle(.tertiary)
                    .accessibilityLabel("没有截图")
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .task(id: LoadKey(url: url, revision: revision, pixels: longestSide)) {
            image = nil
            guard let url else { return }
            let result = await CaptureReader.read(url, longestSide: longestSide)
            guard !Task.isCancelled else { return }
            image = result
        }
    }

    private struct LoadKey: Hashable {
        let url: URL?
        let revision: Int
        let pixels: Int
    }
}

/// 把两张未拉伸的同尺寸图片放在同一个坐标系。拖动只改变裁剪遮罩，
/// 不重采样位图，也不在用户操作时重新打开文件。
struct WipeComparison: View {
    let left: CGImage
    let right: CGImage
    @State private var fraction = 0.5
    @Environment(\.layoutDirection) private var direction

    var body: some View {
        GeometryReader { proxy in
            let size = proxy.size
            let offset = size.width * fraction
            ZStack(alignment: .topLeading) {
                Image(decorative: right, scale: 1).resizable()
                Image(decorative: left, scale: 1).resizable()
                    .mask(alignment: direction == .leftToRight ? .leading : .trailing) {
                        Rectangle().frame(width: offset)
                    }
                Rectangle()
                    .fill(.white)
                    .frame(width: 2)
                    .shadow(color: .black.opacity(0.4), radius: 2)
                    .position(x: offset, y: size.height / 2)
                Image(systemName: "arrow.left.and.right")
                    .font(.system(size: 13, weight: .bold))
                    .foregroundStyle(.white)
                    .frame(width: 33, height: 33)
                    .background(.black.opacity(0.8), in: Circle())
                    .overlay(Circle().stroke(.white, lineWidth: 1.5))
                    .position(x: offset, y: size.height / 2)
            }
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 0).onChanged { value in
                guard size.width > 0 else { return }
                fraction = max(0, min(1, value.location.x / size.width))
            })
        }
        .aspectRatio(CGFloat(left.width) / CGFloat(max(left.height, 1)), contentMode: .fit)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("对比滑块")
        .accessibilityValue("左图 \(Int(fraction * 100))%")
        .accessibilityAdjustableAction { change in
            fraction = max(0, min(1, fraction + (change == .increment ? 0.05 : -0.05)))
        }
    }
}
