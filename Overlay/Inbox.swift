#if DEBUG
import UIKit

@MainActor
final class LoopInbox: UIView {
    var close: (() -> Void)?
    var notify: ((String) -> Void)?
    var recapture: (() -> LoopCapture?)?
    private weak var previewPanel: UIView?
    var isPreviewing: Bool { previewPanel != nil }
    private var records = [LoopRecord]()
    private var managing = false
    private var trash = false
    private var chosen = Set<LLTrashRequest.Entry>()
    private var current: String?
    private let body = UIStackView()
    private let scroll = UIScrollView()
    private let header = LoopUI.label("我的标注", size: 24, weight: .bold)
    private weak var progressLabel: UILabel?
    private weak var batchLabel: UILabel?
    private var rows = [String: UIButton]()
    private var drafts = LLDraftSelection()
    // 同批切换详情时保留尚未提交的意见。仅保留在这次打开的收件箱内，
    // 键包含轮次，避免新版本沿用旧版的反馈。
    private var comments = [String: String]()
    private var busy = false
    private lazy var nextButton = LoopUI.button("nextReview", "下一条", symbol: "chevron.right") { [weak self] in
        // 点击时再次以当前快照查找，只跳到那条详情，不提交对当前页的任何决定。
        guard let self, let other = self.nextReview else { return }
        self.current = other.ticket.id
        self.render()
    }
    private lazy var back = LoopUI.button("back", "返回", symbol: "chevron.backward", iconOnly: true) { [weak self] in
        self?.current = nil
        self?.render()
    }

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = UIColor.black.withAlphaComponent(0.22)
        let sheet = UIView()
        sheet.backgroundColor = .systemGroupedBackground
        sheet.layer.cornerRadius = 30
        sheet.layer.cornerCurve = .continuous
        sheet.layer.maskedCorners = [.layerMinXMinYCorner, .layerMaxXMinYCorner]
        sheet.translatesAutoresizingMaskIntoConstraints = false
        addSubview(sheet)
        let dismiss = LoopUI.button("dismiss", "关闭收件箱", symbol: "xmark.circle.fill", iconOnly: true) { [weak self] in self?.close?() }
        let top = LoopUI.stack([back, header, UIView(), nextButton, dismiss], row: true, gap: 4)
        header.adjustsFontSizeToFitWidth = true
        header.minimumScaleFactor = 0.7
        top.translatesAutoresizingMaskIntoConstraints = false
        sheet.addSubview(top)
        body.axis = .vertical
        body.spacing = 12
        scroll.translatesAutoresizingMaskIntoConstraints = false
        sheet.addSubview(scroll)
        scroll.keyboardDismissMode = .interactive
        body.translatesAutoresizingMaskIntoConstraints = false
        scroll.addSubview(body)
        NSLayoutConstraint.activate([
            sheet.topAnchor.constraint(equalTo: safeAreaLayoutGuide.topAnchor, constant: 18),
            sheet.leadingAnchor.constraint(equalTo: leadingAnchor),
            sheet.trailingAnchor.constraint(equalTo: trailingAnchor),
            sheet.bottomAnchor.constraint(equalTo: bottomAnchor),
            top.leadingAnchor.constraint(equalTo: sheet.leadingAnchor, constant: 20),
            top.trailingAnchor.constraint(equalTo: sheet.trailingAnchor, constant: -16),
            top.topAnchor.constraint(equalTo: sheet.topAnchor, constant: 14),
            top.heightAnchor.constraint(equalToConstant: 46),
            scroll.topAnchor.constraint(equalTo: top.bottomAnchor, constant: 10),
            scroll.leadingAnchor.constraint(equalTo: sheet.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: sheet.trailingAnchor),
            scroll.bottomAnchor.constraint(equalTo: keyboardLayoutGuide.topAnchor),
            body.widthAnchor.constraint(equalTo: scroll.frameLayoutGuide.widthAnchor, constant: -36),
            body.leadingAnchor.constraint(equalTo: scroll.contentLayoutGuide.leadingAnchor, constant: 18),
            body.trailingAnchor.constraint(equalTo: scroll.contentLayoutGuide.trailingAnchor, constant: -18),
            body.topAnchor.constraint(equalTo: scroll.contentLayoutGuide.topAnchor, constant: 4),
            body.bottomAnchor.constraint(equalTo: scroll.contentLayoutGuide.bottomAnchor, constant: -30)
        ])
        render()
    }
    required init?(coder: NSCoder) { nil }

    func update(_ incoming: [LoopRecord]) {
        // 轮询得到相同状态时不重建视图，以保留输入焦点、滚动和对比位置。
        guard !busy else { return }
        let prior = records
        records = incoming
        if let current,
           let before = prior.first(where: { $0.ticket.id == current }),
           let now = incoming.first(where: { $0.ticket.id == current }),
           sameRound(before, now) {
            // 另一页的复拍可能刚到达。只更新批次数字和导航入口，保留当前意见、对比滑块和焦点。
            refreshBatch(now)
            if before.progress == now.progress { return }
            // 高频进度更新只改原位文字，避免反复重建视图、解码图片或重置滚动位置。
            if let progressLabel, let progress = now.progress {
                progressLabel.text = progress
                return
            }
        }
        // 列表中的批次进度也应原位更新。滚动或按住某一行时收到新步骤，
        // 不要拆掉手指下面的按钮，更不能让原来的点按意外落到另一条记录。
        if current == nil, prior.count == incoming.count,
           zip(prior, incoming).allSatisfy({ sameRound($0.0, $0.1) }) {
            for (before, now) in zip(prior, incoming) where before.progress != now.progress {
                if let row = rows[now.ticket.id] { updateRow(row, item: now) }
            }
            return
        }
        render(resetScroll: current != nil)
    }

    private func sameRound(_ lhs: LoopRecord, _ rhs: LoopRecord) -> Bool {
        lhs.entry == rhs.entry && lhs.deleted == rhs.deleted && lhs.trashPending == rhs.trashPending &&
            lhs.ticket.id == rhs.ticket.id && lhs.state == rhs.state &&
            lhs.round?.number == rhs.round?.number && lhs.round?.installID == rhs.round?.installID &&
            lhs.pendingNote == rhs.pendingNote &&
            lhs.round?.reply == rhs.round?.reply && lhs.report?.currentSend == rhs.report?.currentSend &&
            lhs.report?.sourceLocations == rhs.report?.sourceLocations
    }

    private var nextReview: LoopRecord? {
        guard let current, let item = records.first(where: { $0.ticket.id == current }),
              let send = item.report?.currentSend else { return nil }
        // 只在同一批次切换，避免误跳到另一项旧任务。多条未验收时按当前列表顺序循环。
        let ready = records.filter {
            $0.ticket.id != current && $0.report?.currentSend == send && ["review", "answered"].contains($0.state)
        }
        return ready.first(where: { $0.ticket.created < item.ticket.created }) ?? ready.first
    }

    private func refreshBatch(_ selected: LoopRecord) {
        nextButton.isHidden = nextReview == nil
        guard let id = selected.report?.currentSend else { return }
        let batch = LLBatchProgress(id: id, entries: records.map { ($0.ticket, $0.report) })
        batchLabel?.text = batch.title + "\n" + batch.detail
    }

    private func render(resetScroll: Bool = true) {
        progressLabel = nil
        batchLabel = nil
        nextButton.isHidden = true
        rows.removeAll(keepingCapacity: true)
        body.arrangedSubviews.forEach { $0.removeFromSuperview() }
        if resetScroll { scroll.setContentOffset(.zero, animated: false) }
        if let id = current, let selected = records.first(where: { $0.ticket.id == id && !$0.deleted && !$0.trashPending }) {
            header.text = "标注详情"
            back.isHidden = false
            detail(selected)
            return
        }
        header.text = "我的标注"
        current = nil
        back.isHidden = true
        let manage = LoopUI.button("manageHistory", managing ? "完成" : "管理记录") { [weak self] in
            guard let self else { return }
            self.managing.toggle()
            self.chosen.removeAll()
            self.render()
        }
        let bin = LoopUI.button("recentlyDeleted", trash ? "返回记录" : "最近删除", symbol: "trash") { [weak self] in
            guard let self else { return }
            self.trash.toggle()
            self.managing = false
            self.chosen.removeAll()
            self.render()
        }
        if trash { body.addArrangedSubview(bin) }
        else { body.addArrangedSubview(LoopUI.stack([manage, UIView(), bin], row: true, gap: 4)) }
        if managing || trash { renderManagement(); return }
        let records = self.records.filter { !$0.deleted }
        let unsent = records.filter { $0.state == "draft" }
        drafts.refresh(unsent.map(\.ticket.id))
        if !unsent.isEmpty {
            let chosen = unsent.filter { drafts.selected.contains($0.ticket.id) }
            let ids = chosen.map(\.ticket.id)
            let pages = Set(chosen.map(\.ticket.page)).count
            let summary = "已选 \(ids.count)/\(unsent.count) 条 · \(pages) 页 · 每批最多 \(LLDraftSelection.limit) 条"
            let label = LoopUI.label(summary, size: 15, weight: .semibold)
            label.accessibilityIdentifier = "loop.selectionSummary"
            body.addArrangedSubview(label)
            body.addArrangedSubview(LoopUI.label("请逐条核对全屏内容。仅将已勾选的图像和备注交给 Codex。", size: 14, color: .secondaryLabel))
            let send = LoopUI.button("send", "发送 \(ids.count) 条给 Codex", symbol: "paperplane.fill", primary: true) { [weak self] in
                // 捕获用户刚刚看到的有序集合。发送中有其他草稿同步到达，也不得并入。
                guard !ids.isEmpty, ids.count <= LLDraftSelection.limit else { return }
                self?.perform { try await LoopStore.shared.send(ids: ids) }
            }
            send.isEnabled = !ids.isEmpty
            send.heightAnchor.constraint(equalToConstant: 48).isActive = true
            body.addArrangedSubview(send)
        }
        if records.isEmpty {
            body.addArrangedSubview(LoopUI.label("暂无标注。请先轻点侧边的标注按钮，在应用中圈选问题并保存。", color: .secondaryLabel))
        }
        // 草稿与待本人确认项优先，保留相同区域内原来的时间顺序。
        let groups = [("待发送", unsent), ("待你确认", records.filter { ["review", "answered"].contains($0.state) }),
                      ("处理与历史", records.filter { !["draft", "review", "answered"].contains($0.state) })]
        var index = 0
        for (title, items) in groups where !items.isEmpty {
            body.addArrangedSubview(LoopUI.label("\(title) · \(items.count)", size: 14, weight: .semibold, color: .secondaryLabel))
            for item in items {
                addRow(item, index: index)
                index += 1
            }
        }
    }

    /// 管理多选与发送草稿使用两份独立选择，轮询期间只保留版本未变化的记录。
    private func renderManagement() {
        header.text = trash ? "最近删除" : "管理记录"
        let visible = records.filter { $0.deleted == trash }
        let allowed = Set(visible.filter { !$0.trashPending && $0.entry.editable }.map(\.entry))
        chosen.formIntersection(allowed)
        body.addArrangedSubview(LoopUI.label("待领取可直接删除。处理中请先在详情停止本批。保留 30 天，恢复不会自动重发。",
                                            size: 14, color: .secondaryLabel, lines: 0))
        let request = LLTrashRequest(restore: trash, entries: Array(chosen))
        // 只有全选待领取项时才提供批量撤销，混合选择不隐式跳过任何项目。
        if !trash && !chosen.isEmpty && chosen.allSatisfy({ $0.allows(.withdraw) }) {
            let withdrawal = LLTrashRequest(restore: false, entries: request.entries, action: .withdraw)
            body.addArrangedSubview(LoopUI.button("withdrawSelection", "撤销发送（\(chosen.count)）") { [weak self] in
                self?.perform { try await LoopStore.shared.recycle(withdrawal) }
            })
        }
        let action = LoopUI.button("applyHistory", "\(trash ? "恢复" : "移入最近删除")（\(chosen.count)）", primary: true) { [weak self] in
            self?.perform { try await LoopStore.shared.recycle(request) }
        }
        action.isEnabled = !chosen.isEmpty
        body.addArrangedSubview(action)
        if visible.isEmpty { body.addArrangedSubview(LoopUI.label("暂无记录", color: .secondaryLabel)) }
        for item in visible {
            let entry = item.entry
            let selected = chosen.contains(entry)
            let button = LoopUI.button("history." + entry.id, item.ticket.note,
                                       symbol: selected ? "checkmark.circle.fill" : "circle") { [weak self] in
                guard let self else { return }
                if selected { self.chosen.remove(entry) } else { self.chosen.insert(entry) }
                self.render(resetScroll: false)
            }
            button.contentHorizontalAlignment = .leading
            button.configuration?.subtitle = item.status
            if let stamp = item.report?.deletedAt, !item.trashPending {
                button.configuration?.subtitle = "到期 " + Date(timeIntervalSince1970: stamp + 2592000).formatted()
            }
            button.isEnabled = allowed.contains(entry) && (selected || chosen.count < 500)
            body.addArrangedSubview(button)
        }
    }

    private func addRow(_ item: LoopRecord, index: Int) {
        let button = LoopUI.button("item.\(index)", item.ticket.note) { [weak self] in
            self?.current = item.ticket.id
            self?.render()
        }
        var config = button.configuration
        config?.titleLineBreakMode = .byTruncatingTail
        config?.titlePadding = 6
        config?.background.backgroundColor = .secondarySystemGroupedBackground
        config?.contentInsets = NSDirectionalEdgeInsets(top: 16, leading: 16, bottom: 16, trailing: 16)
        button.configuration = config
        button.contentHorizontalAlignment = .leading
        button.isEnabled = !item.trashPending
        rows[item.ticket.id] = button
        updateRow(button, item: item)
        if item.state == "draft" {
            let id = item.ticket.id
            let checked = drafts.selected.contains(id)
            let toggle = LoopUI.button("select.\(index)", "选择 · " + item.ticket.note,
                                       symbol: checked ? "checkmark.circle.fill" : "circle", iconOnly: true) { [weak self] in
                guard let self else { return }
                self.drafts.toggle(id)
                self.render(resetScroll: false)
            }
            toggle.isSelected = checked
            toggle.tintColor = LoopUI.accent
            toggle.isEnabled = checked || drafts.selected.count < LLDraftSelection.limit
            toggle.widthAnchor.constraint(equalToConstant: 44).isActive = true
            body.addArrangedSubview(LoopUI.stack([toggle, button], row: true, gap: 4))
        } else {
            body.addArrangedSubview(button)
        }
    }

    private func updateRow(_ button: UIButton, item: LoopRecord) {
        let round = item.report?.displayNumber.map { " · 第 \($0) 轮" } ?? ""
        let step = ["working", "waiting"].contains(item.state) ? item.progress.map { "\n" + $0 } ?? "" : ""
        let batch = item.report?.currentSend.map { " · " + String($0.prefix(6)) } ?? ""
        let status = item.status + round + batch + "\n" + item.ticket.page + step
        button.configuration?.subtitle = "\(item.ticket.kind == "ask" ? "提问" : "修复")  ·  " + status
        button.accessibilityValue = status
    }

    /// 操作只针对渲染时的快照。菜单展开后即使拉到了新报告，提交时也会再校验执行号。
    private func recordActions(_ entry: LLTrashRequest.Entry) {
        if entry.allows(.stop) {
            let request = LLTrashRequest(restore: false, entries: [entry], action: .stop)
            let confirm = UIAction(title: "确认停止本批", attributes: .destructive) { [weak self] _ in
                self?.perform { try await LoopStore.shared.recycle(request) }
            }
            var config = UIButton.Configuration.tinted()
            config.title = "停止本批处理"
            config.baseForegroundColor = .systemRed
            let button = UIButton(configuration: config)
            button.accessibilityIdentifier = "loop.stopBatch"
            button.menu = UIMenu(title: LLTrashRequest.stopNotice, children: [confirm])
            button.showsMenuAsPrimaryAction = true
            body.addArrangedSubview(button)
            return
        }
        guard entry.allows(.withdraw) || entry.allows(.resend) else { return }
        let withdraw = entry.allows(.withdraw)
        let request = LLTrashRequest(restore: false, entries: [entry], action: withdraw ? .withdraw : .resend)
        let toggle = LoopUI.button(withdraw ? "withdraw" : "resend", withdraw ? "撤销发送" : "重新发送",
                                   symbol: withdraw ? "arrow.uturn.left" : "paperplane") { [weak self] in
            self?.perform { try await LoopStore.shared.recycle(request) }
        }
        let deletion = LLTrashRequest(restore: false, entries: [entry])
        let delete = LoopUI.button("delete", "移入最近删除", symbol: "trash") { [weak self] in
            self?.perform { try await LoopStore.shared.recycle(deletion) }
        }
        delete.tintColor = .systemRed
        body.addArrangedSubview(toggle)
        body.addArrangedSubview(delete)
    }

    private func detail(_ selected: LoopRecord) {
        let ticket = selected.ticket
        body.addArrangedSubview(LoopUI.label(ticket.note, size: 18, weight: .semibold, lines: 4))
        let number = selected.round?.number
        let roundText = selected.report?.displayNumber.map { "  ·  第 \($0) 轮" } ?? ""
        body.addArrangedSubview(LoopUI.label("\(ticket.kind == "ask" ? "提问" : "修复")  ·  \(selected.status)\(roundText)",
                                            size: 14, weight: .medium, color: LoopUI.accent))
        if selected.report?.currentSend != nil {
            let label = LoopUI.label("", size: 14, weight: .medium)
            label.accessibilityIdentifier = "loop.batch"
            body.addArrangedSubview(label)
            batchLabel = label
            refreshBatch(selected)
        }
        let context = [ticket.page, ticket.targetName].compactMap { $0 }.joined(separator: " · ")
        body.addArrangedSubview(LoopUI.label(context, size: 13, color: .secondaryLabel, lines: 3))
        if let observations = ticket.observations {
            body.addArrangedSubview(LoopUI.label(observations.summary, size: 12, color: .secondaryLabel, lines: 0))
        }
        if let source = selected.report?.primaryLocations.first {
            body.addArrangedSubview(LoopUI.label("领取时 · " + source.caption, size: 13, color: .secondaryLabel))
        }
        if let progress = selected.progress {
            let label = LoopUI.label(progress, size: 15, weight: .medium)
            label.accessibilityIdentifier = "loop.progress"
            progressLabel = label
            body.addArrangedSubview(label)
        }
        recordActions(selected.entry)
        if selected.state == "waiting", let round = selected.round, round.installID == LoopBuild.id {
            if ticket.elements?.first?.isAmbiguous != true {
                body.addArrangedSubview(LoopUI.button("recapture", "手动复拍", symbol: "camera") { [weak self] in
                    self?.previewCapture(selected)
                })
            }
            let decision = LLDecision(id: ticket.id, number: round.number, action: "abandon",
                                      comment: "", installID: round.installID)
            let confirm = UIAction(title: "确认结束并标记未验证", attributes: .destructive) { [weak self] _ in
                self?.perform { try await LoopStore.shared.decide(decision) }
            }
            var config = UIButton.Configuration.tinted()
            config.title = "放弃本轮复拍"
            let button = UIButton(configuration: config)
            button.accessibilityIdentifier = "loop.abandonCapture"
            button.menu = UIMenu(title: LLDecision.abandonNotice, children: [confirm])
            button.showsMenuAsPrimaryAction = true
            body.addArrangedSubview(button)
        }
        let awaiting = selected.report?.awaitingReply == true
        if let pending = selected.pendingNote, !pending.isEmpty {
            body.addArrangedSubview(LoopUI.label("补充要求 · " + pending, size: 14, color: .secondaryLabel))
        } else if !awaiting, let request = selected.round?.request, request != ticket.note, !request.isEmpty {
            body.addArrangedSubview(LoopUI.label("本轮要求 · " + request, size: 14, color: .secondaryLabel))
        }

        // 只把已复拍的当轮作为右图。上一轮若仅有问答，左侧可选择最近一次有结果图的修复。
        let preview = LoopPreview()
        let captures = selected.report?.capturedRounds ?? []
        let currentImage = ["review", "accepted", "accepting", "returning"].contains(selected.state)
            && captures.last?.number == number ? number : nil
        if let currentImage {
            let caption = LoopUI.label("最初画面   ↔   第 \(currentImage) 轮", size: 13, color: .secondaryLabel)
            caption.textAlignment = .center
            if let previous = captures.dropLast().last?.number {
                let picker = UISegmentedControl(items: ["最初画面", "第 \(previous) 轮"])
                picker.accessibilityIdentifier = "loop.baseline"
                picker.selectedSegmentIndex = 0
                picker.addAction(UIAction { [weak picker, weak preview, weak caption] _ in
                    let left = picker?.selectedSegmentIndex == 1 ? previous : nil
                    let title = left.map { "第 \($0) 轮" } ?? "最初画面"
                    caption?.text = "\(title)   ↔   第 \(currentImage) 轮"
                    preview?.load(ticket: ticket, baseline: left, result: currentImage)
                }, for: .valueChanged)
                body.addArrangedSubview(picker)
            }
            body.addArrangedSubview(caption)
        }
        body.addArrangedSubview(preview)
        if !awaiting, let reply = selected.round?.reply, !reply.isEmpty {
            body.addArrangedSubview(LoopUI.label(reply, size: 15, color: .secondaryLabel))
        }
        if let number, ["review", "answered"].contains(selected.state) {
            let accept = LoopUI.button("accept", "接受并关闭", symbol: "checkmark", primary: true) { [weak self] in
                let decision = LLDecision(id: ticket.id, number: number, action: "accept", comment: "")
                self?.perform { try await LoopStore.shared.decide(decision) }
            }
            accept.heightAnchor.constraint(equalToConstant: 46).isActive = true
            if selected.state == "review" {
                accept.isEnabled = false
                preview.ready = { [weak accept] available in accept?.isEnabled = available }
            }
            body.addArrangedSubview(accept)
            let field = UITextField()
            let key = "\(ticket.id).\(number)"
            field.text = comments[key]
            field.addAction(UIAction { [weak self, weak field] _ in
                self?.comments[key] = field?.text
            }, for: .editingChanged)
            field.accessibilityIdentifier = "loop.comment"
            field.placeholder = "还有什么需要调整？"
            field.borderStyle = .roundedRect
            field.heightAnchor.constraint(equalToConstant: 46).isActive = true
            body.addArrangedSubview(field)
            let sendBack = LoopUI.button("return", "退回给 Codex", symbol: "arrow.uturn.left") { [weak self, weak field] in
                let text = (field?.text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                // 与 Mac 端验收采用相同的计数规则，避免组合表情使已提交的意见超限。
                guard !text.isEmpty, text.unicodeScalars.count <= 2000 else {
                    self?.notify?("请填写 1 至 2000 字的退回理由")
                    return
                }
                let decision = LLDecision(id: ticket.id, number: number, action: "return", comment: text)
                self?.perform { try await LoopStore.shared.decide(decision) }
            }
            body.addArrangedSubview(sendBack)
        }
        preview.load(ticket: ticket, baseline: nil, result: currentImage)
        let history = selected.report?.rounds.dropLast(awaiting ? 0 : 1) ?? []
        if !history.isEmpty {
            body.addArrangedSubview(LoopUI.label("历史轮次", size: 15, weight: .semibold))
        }
        for prior in history.reversed() {
            body.addArrangedSubview(LoopUI.label("第 \(prior.number) 轮 · \(prior.request)\n\(prior.reply)", size: 14, color: .secondaryLabel))
        }
    }

    /// 预览期间阻止轮询抢先提交。保存时使用用户看到的同一帧，仍由 Store 复核版本和页面。
    /// 取消只移除内存中的预览，既不记录用户决定，也不修改草稿。
    private func previewCapture(_ selected: LoopRecord) {
        guard !busy, !isPreviewing, current == selected.ticket.id else { return }
        guard let capture = recapture?() else {
            notify?("无法读取业务窗口，请关闭弹窗并回到前台后重试。")
            return
        }
        let panel = UIView()
        panel.backgroundColor = .systemBackground
        panel.accessibilityViewIsModal = true
        let title = LoopUI.label("请确认下图是原标注页。保存复拍后仍需单独验收。", size: 16, weight: .semibold)
        let photo = UIImageView(image: capture.image)
        photo.contentMode = .scaleAspectFit
        photo.setContentCompressionResistancePriority(.defaultLow, for: .vertical)
        photo.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let cancel = LoopUI.button("cancelCapture", "取消") { [weak panel] in panel?.removeFromSuperview() }
        let save = LoopUI.button("confirmCapture", "保存复拍", symbol: "camera", primary: true) { [weak self, weak panel] in
            guard let self, let panel, self.previewPanel === panel, !self.busy else { return }
            self.perform {
                defer { panel.removeFromSuperview() }
                guard try await LoopStore.shared.saveAfter(capture, for: [selected], confirmed: true) else {
                    throw LoopStore.Failure.changed
                }
            }
        }
        let actions = LoopUI.stack([cancel, save], row: true)
        actions.distribution = .fillEqually
        let stack = LoopUI.stack([title, photo, actions])
        stack.translatesAutoresizingMaskIntoConstraints = false
        loopPin(panel)
        panel.addSubview(stack)
        let safe = panel.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            stack.topAnchor.constraint(equalTo: safe.topAnchor, constant: 12),
            stack.leadingAnchor.constraint(equalTo: safe.leadingAnchor, constant: 16),
            stack.trailingAnchor.constraint(equalTo: safe.trailingAnchor, constant: -16),
            stack.bottomAnchor.constraint(equalTo: safe.bottomAnchor, constant: -12)
        ])
        previewPanel = panel
    }

    private func perform(_ operation: @escaping () async throws -> Void) {
        guard !busy else { return }
        busy = true
        isUserInteractionEnabled = false
        endEditing(true)
        Task {
            defer { busy = false; isUserInteractionEnabled = true }
            do {
                try await operation()
                records = try await LoopStore.shared.all()
                render()
                notify?("已保存，等待 Mac 同步")
            } catch { notify?(error.localizedDescription) }
        }
    }
}

/// 并排与滑动共享两张原始图片，滑块仅改变图层遮罩，避免拖动时重复截屏与 PNG 解码。
@MainActor
private final class LoopPreview: UIView {
    private let mode = UISegmentedControl(items: ["并排查看", "滑动对比"])
    private let before = UIImageView()
    private let after = UIImageView()
    private let area = UIView()
    private let bar = UISlider()
    private let maskLayer = CALayer()
    private let border = UIView()
    private let missing = LoopUI.label("截图不可用，请核对同步状态。", size: 14, color: .secondaryLabel)
    private var imageTask: Task<Void, Never>?
    var ready: ((Bool) -> Void)?
    private var ratio: [Double] = []

    init() {
        super.init(frame: .zero)
        mode.selectedSegmentIndex = 0
        mode.addAction(UIAction { [weak self] _ in self?.setNeedsLayout() }, for: .valueChanged)
        mode.accessibilityIdentifier = "loop.compare"
        bar.value = 0.5
        bar.addAction(UIAction { [weak self] _ in self?.setNeedsLayout() }, for: .valueChanged)
        bar.minimumTrackTintColor = LoopUI.accent
        for imageView in [before, after] {
            area.addSubview(imageView)
            imageView.layer.cornerRadius = 10
            imageView.clipsToBounds = true
        }
        maskLayer.backgroundColor = UIColor.black.cgColor
        border.layer.borderColor = LoopUI.accent.cgColor
        border.layer.borderWidth = 2
        border.layer.cornerRadius = 4
        before.addSubview(border)
        addSubview(mode)
        addSubview(area)
        addSubview(bar)
        missing.textAlignment = .center
        missing.isHidden = true
        addSubview(missing)
        heightAnchor.constraint(equalToConstant: 317).isActive = true
    }
    required init?(coder: NSCoder) { nil }

    /// 切换对比基准时撤销未完成的读取，不把较早完成的旧图覆盖到新选择上。
    func load(ticket: LLTicket, baseline: Int?, result: Int?) {
        imageTask?.cancel()
        ready?(false)
        before.image = nil
        after.image = nil
        border.isHidden = true
        missing.isHidden = true
        setNeedsLayout()
        imageTask = Task { [weak self] in
            let start = await LoopStore.shared.image(ticket.id, round: baseline)
            guard !Task.isCancelled, self != nil else { return }
            let end: UIImage?
            if let result { end = await LoopStore.shared.image(ticket.id, round: result) } else { end = nil }
            guard !Task.isCancelled, let self else { return }
            let complete = start != nil && (result == nil || end != nil)
            missing.isHidden = complete
            if complete {
                before.image = start
                after.image = end
                // 原始红框只适用于最初画面；上一轮控件的位置可能已经改变。
                ratio = baseline == nil ? ticket.rect : []
                border.isHidden = ratio.count != 4 || !ratio.allSatisfy { (0...1).contains($0) }
            }
            ready?(complete && end != nil)
            setNeedsLayout()
        }
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        guard bounds.width > 24 else { return }
        missing.frame = bounds
        mode.isHidden = after.image == nil
        bar.isHidden = mode.isHidden || mode.selectedSegmentIndex == 0
        let inset: CGFloat = mode.isHidden ? 0 : 42
        mode.frame = CGRect(x: 0, y: 0, width: bounds.width, height: 32)
        bar.frame = CGRect(x: 12, y: bounds.height - 31, width: bounds.width - 24, height: 30)
        area.frame = CGRect(x: 0, y: inset, width: bounds.width, height: bounds.height - inset - (bar.isHidden ? 0 : 34))
        guard let image = before.image, image.size.height > 0, image.size.width > 0 else { return }
        let pair = !mode.isHidden && bar.isHidden
        let w = min(pair ? (bounds.width - 14)/2 : bounds.width, area.bounds.height * image.size.width / image.size.height)
        let h = w * image.size.height / image.size.width
        before.frame = CGRect(x: area.bounds.midX - (pair ? w + 7 : w / 2), y: 0, width: w, height: h)
        after.frame = before.frame.offsetBy(dx: pair ? w + 14 : 0, dy: 0)
        if ratio.count == 4, ratio.allSatisfy({ (0...1).contains($0) }) {
            border.frame = CGRect(x: ratio[0] * w, y: ratio[1] * h, width: ratio[2] * w, height: ratio[3] * h)
        }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        after.layer.mask = bar.isHidden ? nil : maskLayer
        maskLayer.frame = CGRect(x: w * CGFloat(bar.value), y: 0, width: w * (1 - CGFloat(bar.value)), height: h)
        CATransaction.commit()
    }
}
#endif
