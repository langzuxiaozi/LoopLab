import SwiftUI

struct Inspector: View {
    @EnvironmentObject private var workspace: Workspace

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 8) {
                Image(systemName: "terminal.fill")
                Text("Codex").font(.headline)
                Spacer()
                if let binding = workspace.snapshot.mcp, binding.ownsQueue {
                    Text(binding.native == true ? (binding.nativePolling ? "原生在线" : "未就绪") :
                         (binding.active ? "处理中" : "已关联"))
                        .foregroundStyle(.blue).font(.caption.weight(.medium))
                    if !binding.session.isEmpty {
                        Text(String(binding.session.suffix(8))).monospaced().font(.caption)
                            .foregroundStyle(.secondary).help(binding.session)
                    }
                } else if workspace.activeCommand != nil && workspace.snapshot.items.contains(where: { $0.stage.inProgress }) {
                    // 标注执行只能通过带执行号的详情按钮停止，不能直接终止运行中的构建、安装进程。
                    Text("处理中").foregroundStyle(.secondary).font(.caption)
                } else if workspace.activeCommand != nil {
                    Button("取消操作") { workspace.cancel() }
                        .controlSize(.small)
                        .help("停止当前操作，不撤销已完成的代码修改")
                } else if workspace.hasPending {
                    Button("处理已发送") { workspace.ask(.run) }
                        .controlSize(.small).disabled(!workspace.canRun)
                } else {
                    Text(workspace.automatic ? "自动处理" : "手动处理")
                        .foregroundStyle(.secondary).font(.caption)
                }
            }
            .padding(.top, 12)
            if let binding = workspace.snapshot.mcp, binding.ownsQueue {
                VStack(alignment: .leading, spacing: 4) {
                    if binding.active && !binding.step.isEmpty {
                        Text(binding.step).font(.callout.weight(.medium)).lineLimit(3)
                            .help(binding.step)
                    }
                    if binding.native == true {
                        // 服务状态与某个批次的处理步骤分别展示。诊断可能较长，保留完整悬浮提示。
                        if let message = binding.nativeMessage, !message.isEmpty,
                           !binding.active || message != binding.step {
                            Text(message).lineLimit(3).help(message).textSelection(.enabled)
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        if binding.nativePolling && binding.autoWake == true && !binding.active {
                            Text("手机发送或退回后，专用线程会自动领取。")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    } else {
                        Text(binding.active ? "请回到当前 Codex 会话继续处理。" :
                             (binding.autoWake == true ? "新标注将唤醒当前 Codex 会话。" : "在已绑定的 Codex 会话中领取标注。"))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else if workspace.busy && !workspace.snapshot.message.isEmpty {
                HStack {
                    ProgressView().controlSize(.small)
                    Text(workspace.snapshot.message).font(.callout).lineLimit(3)
                }
            }
            if let item = workspace.selected {
                TicketInspector(item: item)
                    .id(item.key)
            } else {
                Divider()
                Spacer()
                VStack(alignment: .leading, spacing: 14) {
                    Label("修复", systemImage: "wrench.and.screwdriver").font(.headline)
                    Text("交给 Codex 修改代码，再查看安装后的真实画面。")
                        .foregroundStyle(.secondary).lineSpacing(3)
                    Label("提问", systemImage: "questionmark.bubble").font(.headline)
                    Text("只阅读代码并回答你的问题，无需重新安装。")
                        .foregroundStyle(.secondary).lineSpacing(3)
                }
                Spacer()
                Divider()
                Text("在设备上保存后，标注会同步到此处。只有已发送的标注才会交给 Codex。")
                    .font(.caption).foregroundStyle(.secondary).lineSpacing(3)
            }
        }
        .padding(.horizontal, 16)
        .padding(.bottom, 16)
    }
}

private struct TicketInspector: View {
    @EnvironmentObject private var workspace: Workspace
    let item: Annotation
    @State private var details = false
    // 确认对话框保留打开时的执行号和工程，用户确认时不能重新读取已换轮的选中项。
    private struct StopIntent: Identifiable {
        let request: LLTrashRequest
        let scope: [String]
        var id: String { request.id }
    }
    @State private var stopIntent: StopIntent?
    private struct AbandonIntent: Identifiable {
        let item: Annotation
        let scope: [String]
        var id: String { item.id }
    }
    @State private var abandonIntent: AbandonIntent?

    private var note: Binding<String> {
        Binding(get: { workspace.comments[item.key] ?? "" },
                set: { workspace.comments[item.key] = $0 })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            status
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let id = item.report.currentSend {
                        batchSummary(id)
                    }
                    HStack(alignment: .top, spacing: 10) {
                        CaptureTile(url: item.markedURL, revision: workspace.reloadToken)
                            .frame(width: 32, height: 60)
                            .clipShape(RoundedRectangle(cornerRadius: 5))
                        VStack(alignment: .leading, spacing: 6) {
                            Text(item.ticket.note).font(.headline).textSelection(.enabled)
                            Text((item.isAsk ? "提问" : "修复") + " · " + item.ticket.page)
                                .foregroundStyle(.secondary)
                                .font(.caption)
                        }
                    }
                    if let target = item.ticket.targetName {
                        Label(target, systemImage: "scope")
                            .font(.callout).lineLimit(3).textSelection(.enabled)
                    }
                    let locations = item.report.primaryLocations
                    if !locations.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Label("领取时的源码位置", systemImage: "doc.text.magnifyingglass")
                                .font(.caption.weight(.medium)).foregroundStyle(.secondary)
                            ForEach(locations.indices, id: \.self) { index in
                                Text(locations[index].caption)
                                    .font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                            }
                        }
                    }
                    DisclosureGroup("标注详情", isExpanded: $details) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(Date(timeIntervalSince1970: item.ticket.created), format: .dateTime)
                            Text(workspace.snapshot.bundle)
                            Text(item.ticket.screen)
                            Text(item.ticket.context)
                            if let observations = item.ticket.observations {
                                Text("冻结时的诊断").fontWeight(.semibold)
                                Text(observations.summary).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    Divider()
                    Label("与 Codex 的对话", systemImage: "bubble.left.and.bubble.right")
                        .font(.callout.weight(.medium))
                    if let pending = item.pending ?? item.report.pending, !pending.isEmpty {
                        Text("本轮补充").font(.caption).foregroundStyle(.secondary)
                        Text(pending)
                            .textSelection(.enabled).padding(10)
                            .background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
                            .frame(maxWidth: .infinity, alignment: .trailing)
                    }
                    if item.report.rounds.isEmpty {
                        Text("还没有答复").font(.callout).foregroundStyle(.secondary)
                    }
                    ForEach(item.report.rounds.reversed(), id: \.number) { round in
                        HStack {
                            Divider().frame(height: 12)
                            Text("第 \(round.number) 轮")
                            Spacer()
                        }
                        .font(.caption).foregroundStyle(.secondary)
                        if let send = round.sendID {
                            Text("批次 " + String(send.prefix(6)))
                                .font(.caption).foregroundStyle(.secondary).help(send)
                        }
                        if round.request != item.ticket.note && !round.request.isEmpty {
                            Text(round.request)
                                .textSelection(.enabled).padding(10)
                                .background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
                                .frame(maxWidth: .infinity, alignment: .trailing)
                        }
                        if !round.reply.isEmpty {
                            VStack(alignment: .leading, spacing: 6) {
                                Text("Codex").font(.caption.bold()).foregroundStyle(.blue)
                                Text(round.reply).textSelection(.enabled).lineSpacing(3)
                            }
                            .padding(10)
                            .background(.blue.opacity(0.09), in: RoundedRectangle(cornerRadius: 10))
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            feedback
        }
    }

    private func batchSummary(_ id: String) -> some View {
        // 使用整份快照统计。搜索结果只是展示筛选，不能改变同批任务总数。
        let batch = LLBatchProgress(id: id, entries: workspace.snapshot.items.map { ($0.ticket, $0.report) })
        return VStack(alignment: .leading, spacing: 7) {
            Label(batch.title, systemImage: "square.stack").font(.callout.weight(.medium))
                .help(id).textSelection(.enabled)
            ProgressView(value: Double(batch.accepted), total: Double(max(1, batch.total)))
                .tint(.green).accessibilityLabel("批次已接受")
            Text(batch.detail).foregroundStyle(.secondary).monospacedDigit()
            if !item.report.awaitingReply, let install = item.current?.installID, !install.isEmpty {
                Text("安装版本 " + String(install.prefix(8))).monospaced().help(install)
            }
            if workspace.nextReview(after: item) != nil {
                Button("同批下一条待确认", systemImage: "arrow.right") {
                    workspace.showNextReview(after: item)
                }
                .disabled(workspace.busy)
                .accessibilityIdentifier("mac.nextReview")
            }
        }
        .font(.caption)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(Palette.canvas, in: RoundedRectangle(cornerRadius: 10))
        .accessibilityIdentifier("mac.batch")
    }

    private var status: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Circle().fill(item.stage.color).frame(width: 7, height: 7)
                Text(item.stage.label).font(.headline).foregroundStyle(item.stage.color)
                Spacer()
                if let number = item.report.displayNumber {
                    Text("第 \(number) 轮").font(.caption).foregroundStyle(.secondary)
                }
            }
            if !item.report.message.isEmpty {
                Text(item.report.message)
                    .lineLimit(4)
                    .help(item.report.message)
                    .textSelection(.enabled)
            }
            actions.disabled(!workspace.canAct)
            recordActions
        }
        .font(.callout)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(13)
        .background(item.stage.color.opacity(0.09), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(item.stage.color.opacity(0.15)))
    }

    @ViewBuilder
    private var recordActions: some View {
        let entry = LLTrashRequest.Entry(item.ticket, item.report, state: item.report.state)
        let scope = workspace.snapshot.scope
        if entry.allows(.withdraw) || entry.allows(.resend) {
            HStack {
                let withdraw = entry.allows(.withdraw)
                Button(withdraw ? "撤销发送" : "重新发送") {
                    workspace.recycle(LLTrashRequest(restore: false, entries: [entry],
                                                    action: withdraw ? .withdraw : .resend), scope: scope)
                }.accessibilityIdentifier(withdraw ? "mac.withdraw" : "mac.resend")
                Spacer()
                Button("移入最近删除", role: .destructive) {
                    workspace.recycle(LLTrashRequest(restore: false, entries: [entry]), scope: scope)
                }.accessibilityIdentifier("mac.delete")
            }.disabled(!workspace.canAct)
        } else if entry.allows(.stop) {
            Button("停止本批处理", role: .destructive) {
                stopIntent = StopIntent(request: LLTrashRequest(restore: false, entries: [entry], action: .stop),
                                        scope: scope)
            }
            .disabled(!workspace.ready || workspace.requestingStop)
            .accessibilityIdentifier("mac.stopBatch")
            .alert(item: $stopIntent) { intent in
                Alert(title: Text("停止本批处理？"), message: Text(LLTrashRequest.stopNotice),
                      primaryButton: .destructive(Text("停止本批")) {
                          workspace.recycle(intent.request, scope: intent.scope)
                      }, secondaryButton: .cancel(Text("继续处理")))
            }
        }
    }

    @ViewBuilder
    private var actions: some View {
        switch item.stage {
        case .draft:
            actionButton("加入待处理队列", symbol: "paperplane") { workspace.send(item) }
                .disabled(item.pendingSubmission != nil)
        case .sent where !workspace.sessionOwnsQueue:
            actionButton("交给 Codex 处理", symbol: "arrow.right.circle") { workspace.ask(.run) }
                .disabled(!workspace.canRun)
            if !workspace.busy && !workspace.canRun {
                Text("请先完成上一批的复拍或处理失败任务。").font(.caption)
            }
        case .failed where !workspace.sessionOwnsQueue:
            actionButton("重试失败任务", symbol: "arrow.clockwise") { workspace.ask(.retry) }
        case .failed, .sent:
            if workspace.snapshot.mcp?.native == true {
                Text(item.stage == .sent ? "标注已保存，等待专用线程领取。" : "请查看专用线程的状态和失败原因。")
                    .font(.caption)
            } else {
                Text("请在当前 Codex 会话中继续，不会启动独立任务。").font(.caption)
            }
        case .waiting:
            Button("放弃本轮复拍", role: .destructive) {
                abandonIntent = AbandonIntent(item: item, scope: workspace.snapshot.scope)
            }
            .accessibilityIdentifier("mac.abandon")
            .alert(item: $abandonIntent) { intent in
                Alert(title: Text("结束本轮复拍？"),
                      message: Text("保留代码修改和历史，结果标为未验证。继续处理此目标时请重新圈选。"),
                      primaryButton: .destructive(Text("放弃复拍")) {
                          workspace.abandon(intent.item, scope: intent.scope)
                      }, secondaryButton: .cancel(Text("继续等待")))
            }
        case .review, .answered:
            let blocked = item.stage == .review && workspace.verifiedImageKey != item.key
            actionButton("接受并关闭", symbol: "checkmark.circle") { workspace.decide(item, accept: true) }
                .keyboardShortcut(.return, modifiers: .command)
                .disabled(blocked || !item.canReview)
                .accessibilityIdentifier("mac.accept")
            if blocked {
                Text("请先查看最新一轮结果图。").font(.caption).foregroundStyle(.secondary)
            }
        default:
            EmptyView()
        }
    }

    private func actionButton(_ label: String, symbol: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(label, systemImage: symbol)
                .font(.callout.weight(.medium))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 2)
        }
        .buttonStyle(.borderedProminent)
        .tint(.black)
        .controlSize(.large)
    }

    private var feedback: some View {
        VStack(spacing: 10) {
            TextField(item.canReview ? "还有哪里需要改进？" : "收到答复后可补充说明",
                      text: note, axis: .vertical)
                .textFieldStyle(.plain)
                .lineLimit(3...6)
                .disabled(!item.canReview || workspace.busy)
            HStack {
                if item.canReview {
                    Text("下一轮").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button("退回并补充", systemImage: "arrow.uturn.left") { workspace.decide(item, accept: false) }
                    .controlSize(.small)
                    .disabled(!item.canReview || !workspace.canAct
                              || note.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(12)
        .background(Palette.canvas, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.secondary.opacity(0.18)))
    }
}
