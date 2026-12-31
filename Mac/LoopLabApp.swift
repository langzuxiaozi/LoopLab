import SwiftUI

@main
struct LoopLabApp: App {
    @StateObject private var workspace = Workspace()

    var body: some Scene {
        Window("LoopLab", id: "review") {
            Workbench()
                .environmentObject(workspace)
                .frame(minWidth: 1040, minHeight: 650)
                .task { await workspace.observe() }
                .task { await workspace.refreshDevices() }
                .onDisappear { workspace.disarm() }
        }
        .defaultSize(width: 1280, height: 800)
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("工程与任务…") { workspace.openProjects() }
                    .keyboardShortcut("p", modifiers: [.command, .shift])
                    .disabled(!workspace.ready || workspace.showSetup || workspace.showProjects)
                Button("选择项目与设备…") { workspace.showSetup = true }
                    .keyboardShortcut("n")
                    .disabled(!workspace.canConfigure || workspace.showProjects)
                Button("立即同步") { workspace.sync() }
                    .keyboardShortcut("r")
                    .disabled(!workspace.canAct || workspace.showProjects || workspace.showSetup)
            }
        }
    }
}

/// 采用系统语义背景和文字，兼容暗色模式。朱红只代表标注和需要本人操作的状态。
enum Palette {
    static let accent = Color(red: 0.88, green: 0.25, blue: 0.20)
    static let canvas = Color(nsColor: .windowBackgroundColor)
    static let paper = Color(nsColor: .controlBackgroundColor)
}

extension TicketStage {
    var color: Color {
        switch group {
        case .draft, .inactive: return .secondary
        case .review: return Palette.accent
        case .closed: return .green
        case .failure: return .orange
        case .sent: return .blue
        }
    }
}

/// 与官网操作顺序对应的三栏布局。窄屏保留两个侧栏可读性，额外宽度用于放大证据图。
private struct Workbench: View {
    @EnvironmentObject private var workspace: Workspace
    var body: some View {
        HStack(spacing: 0) {
            Sidebar().frame(width: 240).background(.regularMaterial)
            Divider()
            Group {
                if let item = workspace.selected {
                    ComparisonView(item: item).id(item.key + item.stage.rawValue)
                } else {
                    Welcome()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Palette.canvas)
            Divider()
            Inspector().frame(width: 284).background(Palette.paper)
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if let issue = workspace.visibleIssue {
                VStack(spacing: 0) {
                    Divider()
                    HStack(spacing: 12) {
                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                        ScrollView {
                            Text(issue)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .textSelection(.enabled)
                                .font(.callout)
                        }
                        .frame(height: 44)
                        Button("关闭") { workspace.clearIssue() }
                    }
                    .padding(.horizontal).padding(.vertical, 8)
                    .background(.regularMaterial)
                }
            }
        }
        .sheet(isPresented: $workspace.showSetup) { SetupForm(snapshot: workspace.snapshot) }
        .sheet(isPresented: $workspace.showProjects) { ProjectPanel() }
        .alert(item: $workspace.approval) { approval in
            Alert(
                title: Text(approval.rawValue),
                message: Text(approval.explanation + "\n\n" + workspace.snapshot.projectDetails + "\n"
                              + workspace.deviceLabel),
                primaryButton: .default(Text("继续")) { workspace.approve(approval) },
                secondaryButton: .cancel(Text("取消"))
            )
        }
    }
}

private struct Sidebar: View {
    @EnvironmentObject private var workspace: Workspace
    @State private var showingHistory = false
    @State private var showingBuildWarnings = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 6) {
                Image(systemName: "square.dashed.inset.filled")
                    .foregroundStyle(Palette.accent)
                Text("LoopLab").font(.system(size: 15, weight: .bold, design: .rounded))
                Spacer()
                Button { showingHistory = true } label: { Image(systemName: "trash") }
                    .help("管理记录与最近删除").disabled(!workspace.ready || workspace.snapshot.device.isEmpty)
                    .sheet(isPresented: $showingHistory) {
                        RecordManager(scope: workspace.snapshot.scope).environmentObject(workspace)
                    }
                Button { workspace.openProjects() } label: {
                    Image(systemName: "square.grid.2x2")
                }
                .help("工程与任务  ⇧⌘P").disabled(!workspace.ready)
                if workspace.canConfigure {
                    Button { workspace.showSetup = true } label: { Image(systemName: "slider.horizontal.3") }
                        .help("选择项目与设备  ⌘N")
                }
            }
            .buttonStyle(.plain)
            .padding(.top, 12).padding(.horizontal, 16)
            Button {
                if workspace.snapshot.device.isEmpty { workspace.showSetup = true }
                else { workspace.openProjects() }
            } label: {
                HStack(spacing: 9) {
                    Image(systemName: "app.dashed")
                        .foregroundStyle(.white)
                        .font(.title3.bold())
                        .frame(width: 30, height: 30)
                        .background(.black.gradient, in: RoundedRectangle(cornerRadius: 8))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(workspace.catalog?.current?.name ?? (workspace.snapshot.scheme.isEmpty ? "添加应用" : workspace.snapshot.scheme))
                            .font(.headline).lineLimit(1)
                        Text(workspace.snapshot.projectInput.isEmpty ? "选择工程或工作区" : workspace.snapshot.projectInput)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.head)
                    }
                    Spacer(minLength: 2)
                    Image(systemName: "chevron.up.chevron.down").font(.caption).foregroundStyle(.secondary)
                }
                .padding(10)
                .background(Palette.paper.opacity(0.7), in: RoundedRectangle(cornerRadius: 12))
            }
            .help(workspace.snapshot.projectDetails)
            .buttonStyle(.plain)
            .disabled(!workspace.ready)
            .padding(.horizontal, 10)
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("标注、页面、批次或源码", text: $workspace.search)
                    .textFieldStyle(.plain)
                    .onChange(of: workspace.search) { _, _ in
                        workspace.selection = workspace.selected?.id
                    }
                if !workspace.search.isEmpty {
                    Button { workspace.search = "" } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 16)
            Divider()
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 5) {
                    let rows = workspace.displayed
                    ForEach(TicketGroup.allCases, id: \.self) { group in
                        let items = rows.filter { $0.group == group }
                        if !items.isEmpty {
                            HStack {
                                Text(group.rawValue)
                                Spacer()
                                Text(String(items.count)).monospacedDigit()
                            }
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 8).padding(.top, 6)
                            ForEach(items) { item in
                                TicketRow(item: item, selected: workspace.selected?.id == item.id)
                            }
                        }
                    }
                    if rows.isEmpty {
                        Text(workspace.search.isEmpty ? "这里会显示来自设备的标注" : "未找到匹配的标注")
                            .font(.callout).foregroundStyle(.secondary)
                            .padding(.top, 8).padding(.horizontal, 8)
                    }
                }
                .padding(.horizontal, 8)
            }
            Divider()
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Image(systemName: workspace.snapshot.platform == "sim" ? "iphone.gen3" : "cable.connector")
                    Text(workspace.deviceLabel).font(.headline).lineLimit(1)
                    Spacer()
                    if workspace.busy { ProgressView().controlSize(.small) }
                }
                if let active = workspace.activeCommand {
                    Text(active).font(.caption).foregroundStyle(.secondary)
                } else if workspace.snapshot.synced > 0 {
                    Text("上次同步 \(Date(timeIntervalSince1970: workspace.snapshot.synced), style: .relative)前")
                        .font(.caption).foregroundStyle(.secondary)
                } else {
                    Text("尚未同步").font(.caption).foregroundStyle(.secondary)
                }
                HStack {
                    Button("同步", systemImage: "arrow.triangle.2.circlepath") { workspace.sync() }
                    Spacer()
                    Button("安装开发副本") { workspace.ask(.install) }
                        .disabled(!workspace.allows(.install))
                }
                .controlSize(.small)
                .disabled(!workspace.canAct)
                // 警告独立于安装错误和队列状态。点击时才展开有限行数的本地诊断。
                if let warnings = workspace.snapshot.buildWarnings {
                    Button {
                        showingBuildWarnings = true
                    } label: {
                        Label("上次构建有 \(warnings.count) 条警告", systemImage: "exclamationmark.triangle")
                            .font(.caption)
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(.orange)
                    .popover(isPresented: $showingBuildWarnings) {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("上次成功构建的警告").font(.headline)
                            ScrollView {
                                Text(verbatim: warnings.examples.joined(separator: "\n\n"))
                                    .font(.callout.monospaced())
                                    .textSelection(.enabled)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            Text("最多展示前三条摘要，完整输出保留在本次工程的 build.log 中。")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        .padding().frame(width: 440, height: 290)
                    }
                }
                if let binding = workspace.snapshot.mcp, binding.ownsQueue {
                    VStack(alignment: .leading, spacing: 5) {
                        let title = binding.native == true ? "Codex 原生专用线程" :
                            (binding.active ? "当前会话正在处理" : "已绑定 Codex 会话")
                        Label(title, systemImage: "link")
                            .font(.callout.weight(.medium))
                        HStack {
                            Text(binding.native == true ? workspace.catalog?.background.title ?? binding.wakeLabel : binding.wakeLabel)
                                .font(.caption)
                                .foregroundColor(binding.native == true && !binding.nativePolling ? .orange : .secondary)
                            Spacer()
                            if binding.native == true {
                                Button("管理监听…") { workspace.openProjects() }.controlSize(.small)
                            }
                        }
                        if binding.bound {
                            Button("解除绑定") { workspace.ask(.release) }
                                .disabled(!workspace.allows(.release))
                                .controlSize(.small)
                                .help("解除前请先停止后台监听。只需暂停时，在「管理监听」里停止即可。")
                        }
                    }
                } else {
                    Toggle("自动处理已发送标注", isOn: Binding(
                        get: { workspace.automatic },
                        set: { if $0 { workspace.ask(.automatic) } else { workspace.disarm() } }
                    ))
                    .toggleStyle(.switch).controlSize(.small)
                    .disabled(!workspace.canAct && !workspace.automatic)
                }
            }
            .padding(.horizontal, 16).padding(.bottom, 16)
        }
    }
}

private struct TicketRow: View {
    let item: Annotation
    let selected: Bool
    @EnvironmentObject private var workspace: Workspace

    var body: some View {
        Button { workspace.selection = item.id } label: {
            HStack(spacing: 9) {
                CaptureTile(url: item.markedURL, revision: workspace.reloadToken)
                    .frame(width: 26, height: 48)
                    .clipShape(RoundedRectangle(cornerRadius: 4))
                VStack(alignment: .leading, spacing: 4) {
                    Text(item.ticket.note)
                        .font(.system(size: 13, weight: selected ? .semibold : .regular))
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    Text(item.ticket.page)
                        .font(.caption).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.middle).help(item.ticket.page)
                    HStack(spacing: 4) {
                        Circle().fill(item.stage.color).frame(width: 5, height: 5)
                        Text(item.stage.label)
                        Spacer(minLength: 2)
                        if let batch = item.report.currentSend {
                            Text("#" + batch.prefix(6)).monospaced().help(batch)
                        } else {
                            Text(Date(timeIntervalSince1970: item.ticket.created), format: .dateTime.month().day())
                        }
                    }
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 8).padding(.vertical, 8)
            .background(selected ? Palette.paper : Color.clear, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.primary.opacity(selected ? 0.10 : 0)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("ticket." + item.id)
    }
}

private struct Welcome: View {
    @EnvironmentObject private var workspace: Workspace

    var body: some View {
        VStack(spacing: 20) {
            if !workspace.ready && workspace.visibleIssue == nil {
                ProgressView("正在读取工作区…")
            } else if !workspace.search.isEmpty {
                ContentUnavailableView("未找到标注", systemImage: "magnifyingglass",
                                       description: Text("换一个关键词，或清空搜索。"))
            } else {
                Image(systemName: "iphone.and.arrow.forward.outward")
                    .font(.system(size: 48, weight: .light))
                    .foregroundStyle(Palette.accent)
                Text(workspace.snapshot.device.isEmpty ? "把问题圈在应用里" : "等待第一条标注")
                    .font(.title.bold())
                Text(workspace.snapshot.device.isEmpty
                     ? "选择 Xcode 工程和设备，安装带标注工具的开发副本。"
                     : "在设备上打开开发副本，点屏幕边缘的标签。\n圈出问题区域，写下修改要求或问题。")
                    .multilineTextAlignment(.center).foregroundStyle(.secondary).lineSpacing(4)
                if workspace.ready {
                    HStack {
                        Button("项目与设备…") {
                            if workspace.snapshot.device.isEmpty { workspace.showSetup = true }
                            else { workspace.openProjects() }
                        }
                        if !workspace.snapshot.device.isEmpty {
                            Button("安装开发副本") { workspace.ask(.install) }
                                .buttonStyle(.borderedProminent).disabled(!workspace.allows(.install))
                        }
                    }
                    .controlSize(.large)
                    .disabled(workspace.busy || workspace.sessionActive)
                } else {
                    Button("重新读取") { Task { await workspace.refresh() } }
                }
            }
        }
        .padding(30)
    }
}

/// 独立选择集避免把批量删除与普通列表的当前验收项混淆。
private struct RecordManager: View {
    @EnvironmentObject private var workspace: Workspace
    @Environment(\.dismiss) private var dismiss
    let scope: [String]
    @State private var trash = false
    @State private var selected = Set<LLTrashRequest.Entry>()

    var body: some View {
        let snapshot = workspace.snapshot
        let rows = trash ? snapshot.trash ?? [] : snapshot.items
        // 待收齐的手机批次也占有已到达的草稿。单独删除一条会使清单永远凑不齐。
        let entries = rows.filter { $0.pendingSubmission == nil }.map {
            LLTrashRequest.Entry($0.ticket, $0.report, state: $0.report.state)
        }
        let allowed = Set(entries.filter(\.editable))
        let chosen = selected.intersection(allowed)
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("管理记录").font(.title2.bold())
                Spacer()
                Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            Picker("记录范围", selection: $trash) {
                Text("全部记录").tag(false)
                Text("最近删除（\(snapshot.trash?.count ?? 0)）").tag(true)
            }.pickerStyle(.segmented).labelsHidden()
            Text("待领取的标注可直接删除。处理中请先在详情停止本批。删除后保留 30 天，恢复不会自动重发。")
                .foregroundStyle(.secondary)
            List(rows) { row in
                let key = LLTrashRequest.Entry(row.ticket, row.report, state: row.report.state)
                Toggle(isOn: Binding(get: { selected.contains(key) }, set: { value in
                    if value { selected.insert(key) } else { selected.remove(key) }
                })) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(row.ticket.note).lineLimit(2)
                        if let date = row.report.deletedAt {
                            Text("到期 " + Date(timeIntervalSince1970: date + 2592000).formatted())
                        } else { Text(row.stage.label).foregroundStyle(.secondary) }
                    }.padding(.vertical, 4)
                }.toggleStyle(.checkbox).disabled(!allowed.contains(key) || (!chosen.contains(key) && chosen.count >= 500))
            }.overlay { if rows.isEmpty { Text("暂无记录").foregroundStyle(.secondary) } }
            if let issue = workspace.visibleIssue { Text(issue).foregroundStyle(.red).lineLimit(2) }
            HStack {
                Button(chosen.isEmpty ? "全选可操作项" : "取消选择") {
                    selected = chosen.isEmpty ? Set(entries.filter(\.editable).prefix(500)) : []
                }.disabled(allowed.isEmpty)
                Spacer()
                if !trash && !chosen.isEmpty && chosen.allSatisfy({ $0.allows(.withdraw) }) {
                    Button("撤销发送") {
                        workspace.recycle(LLTrashRequest(restore: false, entries: Array(chosen), action: .withdraw),
                                          scope: scope)
                    }.disabled(!workspace.canAct || scope != snapshot.scope)
                }
                Button("\(trash ? "恢复" : "移入最近删除")（\(chosen.count)）") {
                    workspace.recycle(LLTrashRequest(restore: trash, entries: Array(chosen)), scope: scope)
                }.buttonStyle(.borderedProminent).disabled(chosen.isEmpty || !workspace.canAct || scope != snapshot.scope)
            }
        }
        .padding(22).frame(width: 580, height: 510)
        .onChange(of: trash) { _, _ in selected.removeAll() }
        .onChange(of: allowed) { _, valid in selected.formIntersection(valid) }
        .onChange(of: snapshot.scope) { _, _ in dismiss() }
    }
}
