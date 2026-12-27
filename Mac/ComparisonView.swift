import SwiftUI

/// 同一标注可以比较任意两次有截图的版本。两张图分辨率不一致时仅并排显示，
/// 避免拉伸后产生假的布局差异。历史图不会被误用于本轮验收。
struct ComparisonView: View {
    @EnvironmentObject private var workspace: Workspace
    let item: Annotation
    @State private var leftNumber = 0
    @State private var rightNumber = 0
    @State private var showMarks = true
    @State private var sliding = false
    @State private var loading = false
    @State private var leftImage: CGImage?
    @State private var rightImage: CGImage?

    private var versions: [Version] { item.versions }
    private var left: Version? { versions.first { $0.number == leftNumber } }
    private var right: Version? { versions.first { $0.number == rightNumber && $0.number != leftNumber } }
    private var waiting: Bool {
        !item.isAsk && [.working, .stopping, .building, .waiting, .sent].contains(item.stage)
    }

    private var comparable: Bool {
        guard let leftImage, let rightImage else { return false }
        return leftImage.width == rightImage.width && leftImage.height == rightImage.height
    }

    private struct Pair: Hashable {
        let first: Version?
        let second: Version?
        let marks: Bool
        let reload: Int
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            ZStack {
                Rectangle().fill(Color.primary.opacity(0.025))
                if loading {
                    ProgressView()
                } else if sliding && comparable, let leftImage, let rightImage {
                    WipeComparison(left: leftImage, right: rightImage)
                        .clipShape(RoundedRectangle(cornerRadius: 24))
                        .shadow(color: .black.opacity(0.14), radius: 14, y: 7)
                        .padding(28)
                } else {
                    HStack(alignment: .center, spacing: 18) {
                        shot(leftImage, title: left?.title ?? "初始画面")
                        if right != nil {
                            shot(rightImage, title: right?.title ?? "结果")
                        } else if waiting {
                            pending
                        }
                    }
                    .padding(24)
                }
            }
            Divider()
            footer
        }
        .onAppear {
            rightNumber = versions.last?.number ?? 0
        }
        .task(id: Pair(first: left, second: right, marks: showMarks, reload: workspace.reloadToken)) {
            let pair = Pair(first: left, second: right, marks: showMarks, reload: workspace.reloadToken)
            workspace.verifiedImageKey = nil
            loading = true
            leftImage = nil
            rightImage = nil
            async let first = load(pair.first, mark: pair.marks)
            async let second = load(pair.second, mark: pair.marks)
            let (a, b) = await (first, second)
            guard !Task.isCancelled else { return }
            leftImage = a
            rightImage = b
            loading = false
            if !comparable { sliding = false }
            // 只承认实际解码成功的本轮两图，切换到历史组合或缺图时关闭接受入口。
            if item.stage == .review, let current = item.current, a != nil, b != nil,
               pair.first?.number == current.number || pair.second?.number == current.number {
                workspace.verifiedImageKey = item.key
            }
        }
    }

    private func load(_ version: Version?, mark: Bool) async -> CGImage? {
        guard let version else { return nil }
        if version.number == 0 && mark {
            if let marked = await CaptureReader.read(item.markedURL, longestSide: 2450) { return marked }
        }
        return await CaptureReader.read(version.url, longestSide: 2450)
    }

    private var header: some View {
        HStack(spacing: 10) {
            Text(item.ticket.page)
                .font(.headline).lineLimit(1).truncationMode(.middle).help(item.ticket.page)
            Spacer(minLength: 5)
            Picker("对比方式", selection: $sliding) {
                Text("并排").tag(false)
                Text("滑动").tag(true)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .disabled(!comparable)
            .frame(width: 116)
            let rows = workspace.displayed
            let index = rows.firstIndex(where: { $0.id == item.id }) ?? 0
            HStack(spacing: 8) {
                Button { workspace.move(-1) } label: { Image(systemName: "chevron.left") }
                    .help("上一条")
                    .disabled(index <= 0)
                Text("\(index + 1) / \(rows.count)").monospacedDigit().font(.caption)
                Button { workspace.move(1) } label: { Image(systemName: "chevron.right") }
                    .help("下一条")
                    .disabled(index + 1 >= rows.count)
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 8).padding(.vertical, 5)
            .background(.quaternary, in: Capsule())
            if let current = right ?? left {
                ShareLink(item: current.number == 0 && showMarks ? item.markedURL : current.url) {
                    Image(systemName: "square.and.arrow.up")
                }
                .help("分享当前截图，有对比时分享右图")
                .buttonStyle(.plain)
                .disabled((right == nil ? leftImage : rightImage) == nil)
            }
        }
        .padding(.horizontal, 16)
        .frame(height: 48)
        .background(Palette.paper)
    }

    private var footer: some View {
        HStack(spacing: 10) {
            if versions.count > 1 {
                selector(leftSide: true)
                Image(systemName: "arrow.left.arrow.right").foregroundStyle(.secondary)
                selector(leftSide: false)
            }
            Spacer(minLength: 0)
            if leftNumber == 0 || rightNumber == 0 {
                Toggle("显示标注", isOn: $showMarks)
                    .controlSize(.small)
            }
            if !loading && (leftImage == nil || (right != nil && rightImage == nil)) {
                Button("重新读取") { workspace.reloadToken += 1 }
                    .controlSize(.small)
            }
        }
        .padding(.horizontal, 16)
        .frame(height: 48)
    }

    private func selector(leftSide: Bool) -> some View {
        let label = leftSide ? left?.title : right?.title
        return Menu {
            ForEach(versions) { version in
                Button(version.title) {
                    if leftSide {
                        if rightNumber == version.number { rightNumber = leftNumber }
                        leftNumber = version.number
                    } else {
                        if leftNumber == version.number { leftNumber = rightNumber }
                        rightNumber = version.number
                    }
                }
            }
        } label: {
            Text(label ?? "选择版本")
        }
        .controlSize(.small)
        .fixedSize()
    }

    private func shot(_ image: CGImage?, title: String) -> some View {
        VStack(spacing: 12) {
            if let image {
                Image(decorative: image, scale: 1)
                    .resizable()
                    .scaledToFit()
                    .clipShape(RoundedRectangle(cornerRadius: 22))
                    .shadow(color: .black.opacity(0.14), radius: 12, y: 7)
                    .accessibilityLabel(title)
            } else {
                VStack(spacing: 10) {
                    Image(systemName: "photo.badge.exclamationmark").font(.title)
                    Text("无法读取截图").font(.callout)
                }
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity)
            }
            Text(title).font(.caption.weight(.medium)).foregroundStyle(.secondary)
        }
    }

    private var pending: some View {
        RoundedRectangle(cornerRadius: 24)
            .stroke(style: StrokeStyle(lineWidth: 1.4, dash: [4, 5]))
            .foregroundStyle(.tertiary)
            .aspectRatio(0.48, contentMode: .fit)
            .overlay {
                VStack(spacing: 12) {
                    Image(systemName: "iphone.gen3").font(.title)
                    Text(item.stage.label).font(.headline)
                    if item.stage == .waiting {
                        Text("匹配原页面后自动复拍").font(.caption).multilineTextAlignment(.center)
                    }
                }
                .foregroundStyle(.secondary).padding()
            }
            .padding(.bottom, 27)
    }
}
