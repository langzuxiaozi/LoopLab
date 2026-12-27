import SwiftUI
import UniformTypeIdentifiers

/// 首次连接和后续登记共用识别逻辑。只保留用户实际选过的值，不把上次预览变成手动覆盖。
struct SetupForm: View {
    @EnvironmentObject private var workspace: Workspace
    let registerOnly: Bool
    @State private var project: String
    @State private var device: String
    @State private var scheme = ""
    @State private var target = ""
    @State private var sourceRoot = ""
    @State private var chosenTeam = ""
    @State private var manualTeam = ""
    @State private var advanced = false
    @State private var revision = 0
    @State private var stopped: DiscoveryRequest?
    @State private var refreshFor: DiscoveryRequest?
    @State private var step = DiscoveryStep.initial
    @State private var started = Date()
    @State private var response: (request: DiscoveryRequest, info: ProjectDiscovery?, error: String?)?
    // 确认歧义后仍可从高级设置改选。候选仅供展示，保存只使用最新的完整响应。
    @State private var schemes = [String]()
    @State private var targets = [String]()

    init(snapshot: WorkspaceSnapshot, registerOnly: Bool = false) {
        self.registerOnly = registerOnly
        _project = State(initialValue: snapshot.projectInput)
        _device = State(initialValue: snapshot.device)
    }

    private var chosen: Destination? { workspace.destinations.first { $0.id == device } }
    private func clean(_ value: String) -> String { value.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var request: DiscoveryRequest? {
        guard let chosen, !clean(project).isEmpty else { return nil }
        return DiscoveryRequest(project: clean(project), device: device, platform: chosen.platform,
                                scheme: clean(scheme), target: clean(target), sourceRoot: clean(sourceRoot),
                                revision: revision)
    }

    // 把当前请求移出 .task 的身份即可取消其 CLI，用户仍保留工程、设备和手动输入。
    private var activeRequest: DiscoveryRequest? { request == stopped ? nil : request }
    private var result: ProjectDiscovery? { response?.request == activeRequest ? response?.info : nil }
    private var reading: Bool { activeRequest != nil && response?.request != activeRequest }
    private var selectedTeam: String? { result?.signing?.selected(pick: chosenTeam, manual: manualTeam) }
    private var canSave: Bool {
        guard let chosen, result?.complete == true, workspace.ready, !workspace.busy,
              !workspace.findingDevices, !workspace.sessionActive, registerOnly || workspace.canConfigure
        else { return false }
        return chosen.platform != "device" || selectedTeam != nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(registerOnly ? "登记工程与设备" : "项目与设备").font(.title2.bold())
            Text("选择工程和设备后自动读取 Debug 设置。支持最低部署版本为 iOS 15 及以上的 App，标注设备需运行 iOS 17 或更高版本。")
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(alignment: .leading, spacing: 15) {
                    inputs
                    Divider()
                    preview
                    Divider()
                    advancedSettings
                }
                .padding(.horizontal, 4).padding(.vertical, 3)
                .textFieldStyle(.roundedBorder)
                .disabled(workspace.busy)
            }
            .frame(height: advanced ? 448 : 308)
            if let error = workspace.issue ?? workspace.deviceError {
                Text(error).font(.callout).textSelection(.enabled).lineLimit(3).help(error).foregroundStyle(.orange)
            } else {
                Text(registerOnly
                     ? "登记仅保存到本机。当前工程与监听保持不变，不会安装或打开应用。"
                     : "保存后将此工程和设备设为当前目标。确认编辑范围后，可在主窗口安装开发副本。")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            actions
        }
        .padding(24)
        .frame(width: 610)
        .interactiveDismissDisabled(workspace.activeCommand != nil)
        .task { await workspace.refreshDevices() }
        .task(id: activeRequest) { await readProject() }
    }

    private var inputs: some View {
        Grid(alignment: .trailing, horizontalSpacing: 12, verticalSpacing: 12) {
            GridRow {
                Text("工程")
                HStack {
                    if project.isEmpty {
                        Text("选择目录、.xcworkspace 或 .xcodeproj").foregroundStyle(.secondary)
                    } else {
                        Text(project).lineLimit(1).truncationMode(.head).textSelection(.enabled).help(project)
                    }
                    Spacer(minLength: 4)
                    Button("选择…") { chooseProject() }.accessibilityLabel("选择工程或工作区")
                }
            }
            GridRow {
                Text("设备")
                HStack {
                    Picker("设备", selection: Binding(get: { device }, set: changeDevice)) {
                        Text("请选择设备").tag("")
                        if !device.isEmpty && chosen == nil {
                            Text("设备未连接 · " + device.suffix(6)).tag(device)
                        }
                        ForEach(workspace.destinations) { row in
                            Text(row.label + " · " + row.id.suffix(6)).tag(row.id)
                        }
                    }.labelsHidden()
                    Button("刷新", systemImage: "arrow.clockwise") {
                        Task { await workspace.refreshDevices() }
                    }.disabled(workspace.findingDevices)
                }
            }
        }
    }

    @ViewBuilder private var preview: some View {
        HStack {
            Text(result?.cached == true ? "已复用缓存" : result?.history == true ? "已核对历史配置" : "自动识别")
                .font(.headline)
            Spacer()
            if reading {
                Button("取消识别", systemImage: "stop.circle") { stopped = request }
            } else {
                Button("重新读取", systemImage: "arrow.clockwise") {
                    chosenTeam = ""
                    revision += 1
                    refreshFor = request
                }
                .disabled(request == nil)
                .help("跳过本次缓存，从 Xcode 重新读取构建设置")
            }
        }
        if request == nil {
            Text("请选择工程和已连接的设备。").foregroundStyle(.secondary)
        } else if request == stopped {
            Text("识别已取消。可重新读取或更换工程和设备。").foregroundStyle(.secondary)
        } else if reading {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("\(step.number)/5").monospacedDigit().foregroundStyle(.secondary)
                    Text(step.label).lineLimit(1).truncationMode(.middle).help(step.label)
                    Spacer()
                    TimelineView(.periodic(from: started, by: 1)) { tick in
                        Text("\(max(0, Int(tick.date.timeIntervalSince(started)))) 秒")
                            .monospacedDigit().foregroundStyle(.secondary)
                    }
                }
                ProgressView(value: Double(step.number) - 0.5, total: 5)
                    .accessibilityLabel(step.label)
            }
        } else if let error = response?.error {
            Text(error).textSelection(.enabled).foregroundStyle(.orange).font(.callout)
                .lineLimit(4).help(error)
            Text("请检查构建入口和依赖，或展开高级设置指定配置。").font(.callout).foregroundStyle(.secondary)
        } else if let info = result {
            if !info.notice.isEmpty {
                Text(info.notice).font(.callout).foregroundStyle(.orange)
            }
            Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 7) {
                if info.container.isEmpty {
                    choice("构建入口", info.containers, action: changeProject)
                } else {
                    detail("构建入口", URL(fileURLWithPath: info.container).lastPathComponent)
                    if info.scheme.isEmpty {
                        choice("Scheme", info.schemes, action: changeScheme)
                    } else if info.target.isEmpty {
                        detail("Scheme", info.scheme)
                        choice("App Target", info.targets, action: changeTarget)
                    } else {
                        detail("Scheme / Target", info.scheme + "  /  " + info.target)
                        detail("Bundle ID", info.bundle)
                        if info.sourceRoot.isEmpty {
                            choice("可编辑目录", info.sourceRoots) { sourceRoot = $0 }
                        } else {
                            detail("可编辑目录", info.sourceRoot)
                        }
                        if let signing = info.signing { teamRow(signing) }
                    }
                }
            }
        }
    }

    private func detail(_ label: String, _ value: String) -> some View {
        GridRow {
            Text(label).foregroundStyle(.secondary)
            Text(value).lineLimit(1).truncationMode(.middle).textSelection(.enabled).help(value)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func choice(_ label: String, _ options: [String], action: @escaping (String) -> Void) -> some View {
        GridRow {
            Text(label)
            Picker(label, selection: Binding(get: { "" }, set: action)) {
                Text("请选择" + label).tag("")
                ForEach(options, id: \.self) { value in Text(value).tag(value) }
            }.labelsHidden()
        }
    }

    @ViewBuilder private func teamRow(_ signing: SigningInfo) -> some View {
        if !clean(manualTeam).isEmpty {
            detail("签名团队", selectedTeam.map { $0 + " · 手动指定" } ?? "Team ID 需要 10 位英文字母或数字")
        } else if !signing.team.isEmpty {
            detail("签名团队", signing.team + (signing.source == .target ? " · 来自 App Target" : " · 已确认的登记"))
        } else if signing.candidates.isEmpty {
            detail("签名团队", "无法确定团队，请在高级设置填写 Team ID")
        } else {
            GridRow {
                Text("签名团队")
                Picker("签名团队", selection: $chosenTeam) {
                    Text(signing.source == .invalid ? "工程团队值异常，请选择" : "请选择开发团队").tag("")
                    ForEach(signing.candidates, id: \.self) { Text($0).tag($0) }
                }.labelsHidden()
            }
        }
    }

    private var advancedSettings: some View {
        DisclosureGroup("高级设置", isExpanded: $advanced) {
            Grid(alignment: .trailing, horizontalSpacing: 12, verticalSpacing: 10) {
                GridRow {
                    Text("工程路径")
                    TextField("目录或工程文件", text: Binding(get: { project }, set: changeProject))
                        .truncationMode(.head)
                }
                overrideRow("Scheme", scheme, result?.scheme, schemes, changeScheme)
                overrideRow("App Target", target, result?.target, targets, changeTarget)
                GridRow {
                    Text("可编辑目录")
                    HStack {
                        TextField(hint(result?.sourceRoot, fallback: "按 App 编译文件识别"), text: $sourceRoot)
                            .truncationMode(.head).accessibilityLabel("可编辑目录")
                        Button("选择…") { chooseSourceRoot() }
                    }
                }
                if chosen?.platform == "device" {
                    GridRow {
                        Text("Team ID")
                        TextField("留空沿用识别结果，手动填写 10 位 Team ID", text: $manualTeam)
                            .accessibilityLabel("手动指定 Team ID")
                    }
                }
                GridRow {
                    Button("恢复自动识别") { reset() }
                    Text("留空自动识别。仅影响 LoopLab 的开发副本，不改写 Xcode 工程。")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }.padding(.top, 10)
        }
    }

    private func hint(_ value: String?, fallback: String) -> String {
        guard let value, !value.isEmpty else { return fallback }
        return value
    }

    private func overrideRow(_ label: String, _ value: String, _ detected: String?, _ options: [String],
                             _ change: @escaping (String) -> Void) -> some View {
        GridRow {
            Text(label)
            HStack {
                TextField(hint(detected, fallback: "自动识别"), text: Binding(get: { value }, set: change))
                    .accessibilityLabel(label)
                if options.count > 1 {
                    Menu("改选") {
                        ForEach(options, id: \.self) { name in
                            Button(name) { change(name) }
                        }
                    }.fixedSize()
                }
            }
        }
    }

    private var actions: some View {
        HStack {
            if workspace.busy || workspace.findingDevices {
                ProgressView().controlSize(.small)
                Text(workspace.findingDevices ? "正在查找设备…" : "正在确认项目…").foregroundStyle(.secondary)
            }
            Spacer()
            Button("取消") {
                if registerOnly { workspace.showRegistration = false }
                else { workspace.showSetup = false }
            }
            .keyboardShortcut(.cancelAction)
            .disabled(workspace.activeCommand != nil)
            Button(registerOnly ? "登记" : "保存") {
                guard let chosen, let result, canSave else { return }
                workspace.configure(result, destination: chosen, team: selectedTeam, registerOnly: registerOnly)
            }
            .keyboardShortcut(.defaultAction)
            .disabled(!canSave)
        }
    }

    private func readProject() async {
        response = nil
        guard let query = activeRequest else { return }
        stopped = nil
        started = Date()
        step = .initial
        let refresh = refreshFor == query
        refreshFor = nil
        do {
            // 普通选择直接查询，避免给缓存命中人为增加固定延迟。只对高级手填保留防抖。
            if advanced && !refresh { try await Task.sleep(for: .milliseconds(300)) }
            let info = try await LoopClient.discover(query, refresh: refresh) { current in
                guard !Task.isCancelled, activeRequest == query else { return }
                step = current
            }
            guard !Task.isCancelled, activeRequest == query else { return }
            if query.scheme.isEmpty { schemes = info.schemes }
            targets = info.targets
            if info.signing?.candidates.contains(chosenTeam) != true { chosenTeam = "" }
            response = (query, info, nil)
        } catch {
            guard !Task.isCancelled, activeRequest == query else { return }
            response = (query, nil, error.localizedDescription)
        }
    }

    // 改动上游输入时同步清空下游手动值。尤其不能将旧团队带给新工程或新设备。
    private func changeProject(_ path: String) {
        project = path
        reset()
    }

    private func changeDevice(_ id: String) {
        guard device != id else { return }
        device = id
        reset()
    }

    private func reset() {
        schemes = []
        changeScheme("")
        revision += 1
    }

    private func changeScheme(_ value: String) {
        scheme = value
        targets = []
        changeTarget("")
    }

    private func changeTarget(_ value: String) {
        target = value
        sourceRoot = ""
        chosenTeam = ""
        manualTeam = ""
    }

    /// 工程和工作区在 Finder 中是包。面板支持直接选择包和普通目录，避免丢掉精确文件名。
    private func chooseProject() {
        let picker = NSOpenPanel()
        picker.canChooseDirectories = true
        picker.canChooseFiles = true
        picker.treatsFilePackagesAsDirectories = false
        picker.allowedContentTypes = [.folder] + ["xcodeproj", "xcworkspace"].compactMap { UTType(filenameExtension: $0) }
        picker.allowsMultipleSelection = false
        picker.prompt = "选择工程或工作区"
        guard picker.runModal() == .OK, let url = picker.url else { return }
        changeProject(url.path)
    }

    private func chooseSourceRoot() {
        let picker = NSOpenPanel()
        picker.canChooseDirectories = true
        picker.canChooseFiles = false
        picker.allowsMultipleSelection = false
        picker.prompt = "选择可编辑目录"
        picker.message = "选择工程根目录可包含所选 App 引用的本地 Pod 和 Swift 包。也可选子目录缩小范围。"
        if clean(project).hasPrefix("/") {
            let url = URL(fileURLWithPath: clean(project))
            picker.directoryURL = ["xcodeproj", "xcworkspace"].contains(url.pathExtension)
                ? url.deletingLastPathComponent() : url
        }
        guard picker.runModal() == .OK, let url = picker.url else { return }
        sourceRoot = url.path
    }
}
