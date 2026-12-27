import SwiftUI

/// 工程目录只查看已同步到本机的任务摘要。选中左侧工程仅筛选任务，明确点「切换工程」
/// 并确认后才改变工作台目标。后台按钮始终指向底栏中标明的当前工程。
struct ProjectPanel: View {
    @EnvironmentObject private var workspace: Workspace
    @State private var projectID: String?
    @State private var deviceKey: String?
    @State private var group: TicketGroup?
    @State private var query = ""
    @State private var pending: Confirmation?
    @State private var newName = ""

    /// 记录点按时看到的目标，确认期间不跟随定时刷新的快照移动。
    private struct Confirmation {
        let action: ProjectAction
        let app: ProjectCatalog.Registration
        let scope: [String]
        let session: String?
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            if let issue = workspace.issue ?? workspace.catalogIssue {
                HStack(spacing: 8) {
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                    Text(issue).lineLimit(2).help(issue).textSelection(.enabled)
                    Spacer()
                    if workspace.issue != nil {
                        Button("关闭提示") { workspace.clearIssue() }
                    }
                }
                .font(.callout).padding(.horizontal, 20).padding(.vertical, 8)
                Divider()
            }
            if let catalog = workspace.catalog {
                HStack(spacing: 0) {
                    sidebar(catalog).frame(width: 242)
                    Divider()
                    queue(catalog).background(Palette.paper)
                }
                Divider()
                background(catalog)
            } else if workspace.catalogIssue != nil {
                ContentUnavailableView("目录暂时不可用", systemImage: "exclamationmark.folder",
                                       description: Text("可点击右上角的刷新按钮重试。"))
            } else {
                ProgressView("正在读取本机目录…").frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .frame(width: 922, height: 598)
        .background(Palette.canvas)
        .sheet(isPresented: $workspace.showRegistration) {
            SetupForm(snapshot: WorkspaceSnapshot(), registerOnly: true)
        }
        .onChange(of: workspace.catalog?.addedID) { _, id in
            // 新登记后仅定位到新条目。没有选择工程、自动安装或启动新线程的副作用。
            if let id { focus(id) }
        }
        .onChange(of: workspace.catalog?.apps.map(\.id)) { _, ids in
            if let ids, let projectID, !ids.contains(projectID) { focus(nil) }
            if let deviceKey, workspace.catalog?.apps.contains(where: { $0.deviceKey == deviceKey }) == false {
                self.deviceKey = nil
            }
        }
        .alert(pending?.action.rawValue ?? "", isPresented: Binding(
            get: { pending != nil }, set: { if !$0 { pending = nil } }
        ), presenting: pending) { request in
            if request.action == .rename {
                TextField("工程显示名称", text: $newName)
            }
            Button("取消", role: .cancel) {}
            Button(request.action.rawValue, role: request.action == .remove ? .destructive : nil) {
                workspace.manage(request.action, app: request.app, scope: request.scope,
                                 session: request.session, name: newName)
            }
            .disabled(request.action == .rename && newName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        } message: { request in
            Text(request.action.explanation + "\n\n" + request.app.name + " · " + deviceTitle(request.app)
                 + "\n" + request.app.details)
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Image(systemName: "square.grid.2x2.fill").foregroundStyle(Palette.accent).font(.title2)
            Text("工程与任务").font(.title2.bold())
            Text("显示本机已同步的记录").font(.callout).foregroundStyle(.secondary)
            Spacer()
            if let active = workspace.activeCommand {
                Text(active).font(.callout).foregroundStyle(.secondary)
            }
            if workspace.activeCommand != nil || workspace.readingProjects {
                ProgressView().controlSize(.small)
            }
            Button { workspace.reloadProjects() } label: { Image(systemName: "arrow.clockwise") }
                .disabled(workspace.readingProjects || workspace.activeCommand != nil || !workspace.ready)
                .help("刷新本机目录，不读取设备")
            Button("登记工程", systemImage: "plus") { workspace.showRegistration = true }
                .disabled(!workspace.ready || workspace.busy || workspace.sessionActive)
            Button("完成") { workspace.showProjects = false }
                .keyboardShortcut(.cancelAction)
        }
        .padding(.vertical, 16).padding(.horizontal, 20)
    }

    private func focus(_ id: String?) {
        projectID = id
        deviceKey = nil
        query = ""
        group = nil
    }

    private func deviceTitle(_ app: ProjectCatalog.Registration) -> String {
        guard let match = workspace.destinations.first(where: {
            $0.platform == app.platform && $0.id == app.device
        }) else { return app.shortDevice }
        return match.name + " · " + app.device.suffix(6)
    }

    private func sidebar(_ catalog: ProjectCatalog) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 6) {
                Button { focus(nil) } label: {
                    HStack {
                        Label("全部工程", systemImage: "tray.2").font(.headline)
                        Spacer()
                        Text(String(catalog.apps.count)).foregroundStyle(.secondary).monospacedDigit()
                    }
                    .padding(10).contentShape(Rectangle())
                    .background(projectID == nil ? Palette.paper : Color.clear, in: RoundedRectangle(cornerRadius: 8))
                }
                .buttonStyle(.plain)
                Divider().padding(.vertical, 5)
                ForEach(catalog.apps) { app in
                    Button { focus(app.id) } label: {
                        HStack(alignment: .top, spacing: 8) {
                            Image(systemName: app.platform == "sim" ? "macwindow" : "iphone")
                                .frame(width: 16).foregroundStyle(.secondary)
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text(app.name).font(.headline).lineLimit(1)
                                    if app.selected {
                                        Text("当前").font(.caption2.bold()).foregroundStyle(Palette.accent)
                                    }
                                }
                                Text(deviceTitle(app)).font(.caption).foregroundStyle(.secondary)
                                    .lineLimit(1).truncationMode(.middle)
                            }
                            Spacer(minLength: 0)
                            Text(String(app.items.count)).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                        }
                        .padding(10).contentShape(Rectangle())
                        .background(projectID == app.id ? Palette.paper : Color.clear, in: RoundedRectangle(cornerRadius: 8))
                    }
                    .buttonStyle(.plain).help(app.details)
                }
            }
            .padding(12)
        }
    }

    private func queue(_ catalog: ProjectCatalog) -> some View {
        let app = catalog.apps.first { $0.id == projectID }
        let rows = catalog.rows(project: projectID, device: deviceKey, group: group, search: query)
        return VStack(alignment: .leading, spacing: 0) {
            if let app { details(app, service: catalog.background) }
            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("工程、标注、页面或批次", text: $query).textFieldStyle(.plain)
                if !query.isEmpty {
                    Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).foregroundStyle(.secondary)
                }
                if app == nil {
                    Picker("设备", selection: $deviceKey) {
                        Text("全部设备").tag(String?.none)
                        ForEach(devices(catalog), id: \.deviceKey) { entry in
                            Text(deviceTitle(entry)).tag(Optional(entry.deviceKey))
                        }
                    }
                    .labelsHidden().frame(width: 190)
                }
                Picker("状态", selection: $group) {
                    Text("全部状态").tag(TicketGroup?.none)
                    ForEach(TicketGroup.allCases, id: \.self) { value in
                        Text(value.rawValue).tag(Optional(value))
                    }
                }
                .labelsHidden().frame(width: 110)
            }
            .padding(.horizontal, 20).padding(.vertical, 13)
            Divider()
            if rows.isEmpty {
                ContentUnavailableView("暂无匹配的任务", systemImage: "tray",
                                       description: Text("可调整筛选条件，或回到当前工程同步设备。"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(rows) { row in
                            task(row)
                            Divider().padding(.leading, 20)
                        }
                    }
                }
            }
            Divider()
            HStack {
                Text("共 \(rows.count) 条任务").monospacedDigit()
                Spacer()
                Text("点击当前工程的任务查看详情，其他工程请先切换。")
            }
            .font(.caption).foregroundStyle(.secondary).padding(.horizontal, 20).padding(.vertical, 10)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    /// 设备可能在多个工程中出现。使用平台和设备 ID 联合去重，避免同名机型混在一起。
    private func devices(_ catalog: ProjectCatalog) -> [ProjectCatalog.Registration] {
        var seen = Set<String>()
        return catalog.apps.filter { seen.insert($0.deviceKey).inserted }
    }

    private func details(_ app: ProjectCatalog.Registration, service: ProjectCatalog.Background) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(app.name).font(.headline).lineLimit(1)
                Text(app.scheme).lineLimit(1).foregroundStyle(.secondary)
                Spacer()
                action(.rename, app)
                if !app.selected {
                    action(.remove, app)
                    action(.select, app).buttonStyle(.borderedProminent)
                }
            }
            HStack {
                Text(app.path).lineLimit(1).truncationMode(.middle)
                Spacer()
                if app.synced > 0 {
                    Text(Date(timeIntervalSince1970: app.synced), format: .dateTime.month().day().hour().minute())
                } else {
                    Text("尚未同步")
                }
            }
            .font(.callout).foregroundStyle(.secondary)
            if !app.selected && (service.managed || service.terminal) {
                Text("请先停止当前工程的监听，再切换工程。")
                    .font(.caption).foregroundStyle(.secondary)
            } else if !app.selected && !workspace.allows(.select, for: app) {
                Text("请等待在途任务和工作台操作完成后再切换。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .help(app.details).padding(.horizontal, 20).padding(.top, 14)
    }

    private func task(_ row: ProjectCatalog.Row) -> some View {
        let entry = row.entry
        return Button {
            if row.app.selected { workspace.openItem(row) }
            else { focus(row.app.id) }
        } label: {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 5) {
                    Text(entry.note).font(.body.weight(.medium)).lineLimit(1)
                    HStack(spacing: 8) {
                        Text(row.app.name).lineLimit(1)
                        Text(row.app.shortDevice).fixedSize()
                        if let page = entry.page, !page.isEmpty {
                            Text(page).lineLimit(1).truncationMode(.middle)
                        }
                        if let send = entry.sendID, !send.isEmpty {
                            Text("#" + send.prefix(6)).monospaced().help(send)
                        }
                        if let round = entry.round, round > 0 { Text("第 \(round) 轮").fixedSize() }
                    }
                    .font(.caption).foregroundStyle(.secondary)
                }
                Spacer(minLength: 4)
                VStack(alignment: .trailing, spacing: 4) {
                    Text(entry.stage.label).foregroundStyle(entry.stage.color).font(.callout.weight(.medium))
                    Text(Date(timeIntervalSince1970: entry.created), format: .dateTime.month().day().hour().minute())
                        .font(.caption).foregroundStyle(.secondary)
                }
                .fixedSize()
                Image(systemName: row.app.selected ? "chevron.right" : "folder").foregroundStyle(.tertiary)
            }
            .padding(.horizontal, 20).padding(.vertical, 11).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(row.app.selected ? "在工作台查看此标注" : "筛选此工程并查看切换选项")
    }

    private func background(_ catalog: ProjectCatalog) -> some View {
        let service = catalog.background
        return HStack(spacing: 12) {
            Image(systemName: "antenna.radiowaves.left.and.right")
                .foregroundStyle(service.ready && service.managed ? Color.green : Color.secondary)
                .font(.title2)
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(service.title).font(.headline)
                    if let app = catalog.current {
                        Text(app.name + " · " + deviceTitle(app)).foregroundStyle(.secondary).lineLimit(1)
                    }
                }
                Text(listenerMessage(service))
                    .font(.callout).foregroundStyle(.secondary).lineLimit(2).help(service.message)
            }
            Spacer()
            if let app = catalog.current, service.supported || service.managed {
                action(service.managed ? .stop : .start, app)
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 14)
    }

    /// 底栏始终显示当前写入目标的监听状态，不能随左侧的只读浏览目标变化。
    private func listenerMessage(_ service: ProjectCatalog.Background) -> String {
        if service.terminal { return "请先在原终端停止监听，再开启后台或切换工程。" }
        if service.supported && !service.managed {
            if workspace.snapshot.mcp?.native != true || workspace.snapshot.mcp?.bound != true {
                return "请先为当前工程激活 Codex 原生专用线程。"
            }
            return "会话已保留，可手动同步。开启后仅在本次登录期间持续监听。"
        }
        return service.message
    }

    private func action(_ action: ProjectAction, _ app: ProjectCatalog.Registration) -> some View {
        Button(action.rawValue) {
            newName = app.name
            pending = Confirmation(action: action, app: app, scope: workspace.snapshot.scope,
                                   session: workspace.snapshot.mcp?.session)
        }
        .disabled(!workspace.allows(action, for: app))
    }
}
