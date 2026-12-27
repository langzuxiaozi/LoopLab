import XCTest

/// 用 Bundle ID 明确启动已安装的测试样本。此工程没有宿主 App、没有业务 Target 依赖，
/// 两段验收之间运行的构建工具因此可以替换样本，测试不会重新装回最初的版本。
final class CartSmoke: XCTestCase {
    // 普通构建回归可独立安装到专用模拟器，避免覆盖正在验收的 Debug 开发副本。
    // 仅切换两个固定样例 ID，不允许通过外部参数随意指定被测试的其他 App。
    private let app = XCUIApplication(bundleIdentifier:
        ProcessInfo.processInfo.environment["CART_PLAIN"] == "YES"
            ? "dev.looplab.sample.cart.plain" : "dev.looplab.sample.cart")
    private let checkoutIssue = "The tab bar overlaps the checkout button on the cart screen. Keep the entire button visible and tappable above the tab bar at every screen size."

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launch()
        XCTAssertTrue(app.buttons["cart.checkout"].waitForExistence(timeout: 10))
    }

    /// 先确认原版确实存在遮挡，避免把测试环境中碰巧安装的修复包当成原图。
    func testPlainCart() {
        XCTAssertFalse(app.buttons["loop.open"].waitForExistence(timeout: 1))
        assertOverlap(true)
        capture("01-原始购物车")
        app.buttons["cart.add.pear"].tap()
        XCTAssertTrue(app.staticTexts["cart.count.pear"].exists)
        XCTAssertEqual(app.staticTexts["cart.count.pear"].label, "2")
        app.buttons["cart.remove.pear"].tap()
        XCTAssertEqual(app.staticTexts["cart.count.pear"].label, "1")
    }

    /// 使用实际真机修复后的业务源码，再做一次完全独立的构建。确认组件不会随业务
    /// 修改进入普通包，同时保证去掉标注工具后按钮仍可用，排除浮层干扰触控的可能。
    func testPlainFixed() {
        XCTAssertFalse(app.buttons["loop.open"].waitForExistence(timeout: 1))
        assertOverlap(false)
        // 按钮颜色更新后，结算文案应保持不变。
        XCTAssertTrue(app.buttons["cart.checkout"].label.contains("立即结算"))
        verifyCheckout()
    }

    /// 第一段仅使用用户可见的控件。圈选区由业务控件实际坐标决定，不依赖某一款手机的尺寸。
    func testAnnotate() {
        assertOverlap(true)
        capture("02-购物车与标注入口")
        let rect = app.buttons["cart.checkout"].frame.insetBy(dx: -5, dy: -4)
        draw(rect: rect)
        enterNote(checkoutIssue)
        sendDrafts()
    }

    /// 提问分支不要求存在布局故障。使用第一屏可见的配送标签，便于在前后两个版本独立验证。
    func testAsk() {
        let delivery = app.staticTexts["已免运费"]
        XCTAssertTrue(delivery.waitForExistence(timeout: 5))
        draw(rect: delivery.frame.insetBy(dx: -8, dy: -6))
        let ask = app.segmentedControls["loop.mode"].buttons["提问"]
        XCTAssertTrue(ask.waitForExistence(timeout: 5))
        ask.tap()
        enterNote("Why is shipping free? Explain the shipping threshold and fee, without changing any code.")
        sendDrafts()
    }

    /// 可在任意阶段运行的只读截图，保存在本次 .xcresult 的附件中。
    func testSnapshot() {
        capture("购物车当前页面")
    }

    /// 只拖动工具条并试画。每次出现备注都选“放弃”，不保存草稿、发送标注或改变已有验收。
    func testMoveToolbar() {
        let open = app.buttons["loop.open"]
        XCTAssertTrue(open.waitForExistence(timeout: 10))
        open.tap()
        let canvas = app.otherElements["loop.canvas"]
        let rect = app.buttons["loop.rect"]
        let pen = app.buttons["loop.pen"]
        let close = app.buttons["loop.close"]
        let note = app.textViews["loop.note"]
        XCTAssertTrue(canvas.waitForExistence(timeout: 5))
        XCTAssertTrue(rect.waitForExistence(timeout: 5))
        let initial = rect.frame
        capture("10-工具条原位")

        // 从真实按钮起拖，终点故意靠近右下角。若工具条简单跟随指尖，最右侧的撤销按钮就会出界。
        let edge = app.coordinate(withNormalizedOffset: CGVector(dx: 0.97, dy: 0.97))
        rect.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
            .press(forDuration: 0.15, thenDragTo: edge)
        XCTAssertGreaterThan(rect.frame.minY, initial.maxY, "工具条应移出原先遮挡的区域")
        XCTAssertGreaterThan(rect.frame.midX, initial.midX, "工具条应能横向移动")
        let screen = app.frame
        for button in [close, pen, rect, app.buttons["loop.undo"]] {
            XCTAssertTrue(screen.contains(button.frame), "工具按钮越过了屏幕边缘")
            XCTAssertTrue(button.isHittable)
        }
        XCTAssertFalse(note.exists, "拖动工具条不能在画布上留下标注")
        capture("11-工具条拖至边缘")

        // 不依赖按钮颜色或未公开的选中状态。自由笔的笔迹有线宽，水平线可添加备注；
        // 同一路径在矩形模式下高度为零，应被忽略。再画有效矩形，排除切换后画布失效。
        let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.20, dy: 0.30))
        let horizontal = start.withOffset(CGVector(dx: screen.width * 0.4, dy: 0))
        let discard = app.buttons["loop.discard"]
        pen.tap()
        start.press(forDuration: 0.15, thenDragTo: horizontal)
        XCTAssertTrue(note.waitForExistence(timeout: 5))
        discard.tap()
        XCTAssertTrue(note.waitForNonExistence(timeout: 5))
        rect.tap()
        start.press(forDuration: 0.15, thenDragTo: horizontal)
        XCTAssertFalse(note.exists)
        start.press(forDuration: 0.15, thenDragTo: horizontal.withOffset(CGVector(dx: 0, dy: 64)))
        XCTAssertTrue(note.waitForExistence(timeout: 5))
        discard.tap()
        close.tap()
        XCTAssertTrue(canvas.waitForNonExistence(timeout: 5))
        XCTAssertTrue(open.waitForExistence(timeout: 5))
    }

    /// 第二段只验证布局、并排查看、拖动对比与按钮可点击性。不会替用户点击接受。
    func testVerify() {
        assertOverlap(false)
        capture("05-修复后的购物车")
        openReview()
        capture("06-前后并排")
        app.segmentedControls["loop.compare"].buttons["滑动对比"].tap()
        let slider = app.sliders.firstMatch
        XCTAssertTrue(slider.waitForExistence(timeout: 5))
        slider.adjust(toNormalizedSliderPosition: 0.65)
        capture("07-滑动对比")
        app.buttons["loop.dismiss"].tap()
        verifyCheckout()
    }

    private func verifyCheckout() {
        let checkout = app.buttons["cart.checkout"]
        XCTAssertTrue(checkout.isHittable)
        checkout.tap()
        XCTAssertTrue(app.buttons["cart.confirm"].waitForExistence(timeout: 5))
        capture("08-结算确认页")
    }

    /// 仅在本人已看过结果、希望以 UI 操作录制接受时，用 TEST_RUNNER_CART_ACCEPT=YES
    /// 显式运行此用例。其他测试即使一次性运行全套也不会默默接受结果。
    func testReview() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["CART_ACCEPT"] == "YES",
                          "仅限本人看过比较结果并明确同意后运行。")
        assertOverlap(false)
        openReview()
        app.buttons["loop.accept"].tap()
        let accepted = app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "已接受")).firstMatch
        XCTAssertTrue(accepted.waitForExistence(timeout: 5))
        capture("09-用户接受")
    }

    private func assertOverlap(_ expected: Bool) {
        let checkout = app.buttons["cart.checkout"]
        let tabs = app.descendants(matching: .any)["cart.tabs"]
        XCTAssertTrue(tabs.waitForExistence(timeout: 5))
        let overlap = checkout.frame.maxY - tabs.frame.minY
        print("购物车结算区域 \(checkout.frame)，底栏 \(tabs.frame)，垂直重叠量 \(overlap) pt")
        XCTAssertEqual(overlap > 0, expected, "结算按钮与底栏垂直重叠量 \(overlap) pt")
    }

    private func draw(rect: CGRect) {
        let tab = app.buttons["loop.open"]
        XCTAssertTrue(tab.waitForExistence(timeout: 10))
        tab.tap()
        let canvas = app.otherElements["loop.canvas"]
        XCTAssertTrue(canvas.waitForExistence(timeout: 5))
        let origin = app.coordinate(withNormalizedOffset: .zero)
        let start = origin.withOffset(CGVector(dx: rect.minX, dy: rect.minY))
        let end = origin.withOffset(CGVector(dx: rect.maxX, dy: rect.maxY))
        start.press(forDuration: 0.15, thenDragTo: end)
    }

    private func enterNote(_ message: String) {
        let field = app.textViews["loop.note"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText(message)
        capture("03-圈选与备注")
        XCTAssertEqual(app.buttons["loop.save"].label, "保存草稿")
        app.buttons["loop.save"].tap()
    }

    private func sendDrafts() {
        let inbox = app.buttons["loop.inbox"]
        XCTAssertTrue(inbox.waitForExistence(timeout: 5))
        inbox.tap()
        let send = app.buttons["loop.send"]
        XCTAssertTrue(send.waitForExistence(timeout: 5))
        // 独立测试不得顺手发出其他未提交草稿。
        XCTAssertEqual(send.label, "发送 1 条给 Codex")
        send.tap()
        XCTAssertTrue(send.waitForNonExistence(timeout: 5))
        capture("04-设备已发送")
    }

    private func openReview() {
        let inbox = app.buttons["loop.inbox"]
        XCTAssertTrue(inbox.waitForExistence(timeout: 10))
        inbox.tap()
        // 近期可能还新增过 Ask。按本测试产生的修改意图精确选择，避免把问答当作修复。
        let item = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@ AND label == %@",
                                                   "loop.item.", checkoutIssue)).firstMatch
        XCTAssertTrue(item.waitForExistence(timeout: 10))
        item.tap()
        XCTAssertTrue(app.buttons["loop.accept"].waitForExistence(timeout: 20))
        XCTAssertTrue(app.segmentedControls["loop.compare"].waitForExistence(timeout: 5))
    }

    private func capture(_ name: String) {
        let screenshot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        screenshot.name = name
        screenshot.lifetime = .keepAlways
        add(screenshot)
    }
}
