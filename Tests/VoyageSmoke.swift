import XCTest

/// 只启动预先安装的行旅手记。测试工程没有宿主依赖，不会换包或触碰其他项目。
final class VoyageSmoke: XCTestCase {
    let app = XCUIApplication(bundleIdentifier: "dev.looplab.sample.voyage")

    override func setUpWithError() throws {
        continueAfterFailure = false
        // 只在每个用例的起点显式选择首页，恢复测试的二次启动不再传入地址。
        app.launchArguments = ["voyage-browse=v1.home"]
        app.launch()
        XCTAssertTrue(app.buttons["journey.route"].waitForExistence(timeout: 10))
        // 两轮手机修改后，普通构建和带标注的开发包都必须显示本人接受的标题。
        XCTAssertTrue(app.buttons["journey.route"].label.contains("今日行程"))
    }

    /// 普通包与开发副本运行相同的业务路径，避免把回归错当成 SDK 接入成效。
    func testOrdinaryBuild() {
        XCTAssertFalse(app.buttons["loop.open"].waitForExistence(timeout: 2))
        screenshot("01-ordinary")
        navigation(prefix: "02")
    }

    /// 试画矩形，看到备注框后只点击放弃，既不发送也不创建本地草稿。
    func testOverlayAndNavigation() {
        let open = app.buttons["loop.open"]
        XCTAssertTrue(open.waitForExistence(timeout: 10))
        XCTAssertTrue(open.isHittable)
        screenshot("03-overlay")
        let bounds = app.buttons["journey.route"].frame
        open.tap()
        let canvas = app.otherElements["loop.canvas"]
        XCTAssertTrue(canvas.waitForExistence(timeout: 5))
        let rect = app.buttons["loop.rect"]
        XCTAssertTrue(rect.waitForExistence(timeout: 5))
        rect.tap()
        let origin = app.coordinate(withNormalizedOffset: .zero)
        let start = origin.withOffset(CGVector(dx: bounds.minX, dy: bounds.minY))
        let end = origin.withOffset(CGVector(dx: bounds.maxX, dy: bounds.maxY))
        start.press(forDuration: 0.15, thenDragTo: end)
        let note = app.textViews["loop.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 5))
        screenshot("04-annotation")
        app.buttons["loop.discard"].tap()
        XCTAssertTrue(note.waitForNonExistence(timeout: 5))
        app.buttons["loop.close"].tap()
        XCTAssertTrue(canvas.waitForNonExistence(timeout: 5))
        XCTAssertTrue(open.waitForExistence(timeout: 5))
        navigation(prefix: "05")
    }

    /// 检查 SwiftUI 在 UIKit 窗口中的操作。分别验证本地 Pod 的温度、SPM 的日期和动态框架的站点。
    private func navigation(prefix: String) {
        let bookmark = app.buttons["journey.bookmark"]
        XCTAssertEqual(bookmark.label, "收藏行程")
        bookmark.tap()
        XCTAssertEqual(bookmark.label, "取消收藏")
        bookmark.tap()
        XCTAssertEqual(bookmark.label, "收藏行程")
        XCTAssertTrue(app.staticTexts["23°C"].exists)
        let day = app.buttons["journey.day.2"]
        XCTAssertTrue(day.label.contains("5月17日"))
        day.tap()
        XCTAssertTrue(day.isSelected)
        XCTAssertTrue(app.staticTexts["21°C"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["山间寻茶"].exists)
        let stop = app.buttons["journey.stop.09:00"]
        XCTAssertTrue(stop.label.contains("龙井村"))
        stop.tap()
        XCTAssertTrue(app.alerts["龙井村"].waitForExistence(timeout: 5))
        app.alerts.buttons["知道了"].tap()
        XCTAssertTrue(app.alerts.firstMatch.waitForNonExistence(timeout: 5))
        let route = app.buttons["journey.route"]
        XCTAssertTrue(route.isHittable)
        route.tap()
        let close = app.buttons["journey.close"]
        XCTAssertTrue(close.waitForExistence(timeout: 5))
        screenshot(prefix + "-itinerary")
        close.tap()
        XCTAssertTrue(close.waitForNonExistence(timeout: 5))
        app.buttons["journey.day.3"].tap()
        XCTAssertTrue(app.staticTexts["19°C"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["巷陌拾光"].exists)
        XCTAssertTrue(app.buttons["journey.stop.09:00"].label.contains("中国美术学院"))
    }

    private func screenshot(_ name: String) {
        let picture = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        picture.name = name
        picture.lifetime = .keepAlways
        add(picture)
    }
}

extension VoyageSmoke {
    /// 只在进程启动时传入业务浏览地址。无参数启动必须真正依靠业务应用保存的位置。
    private func browseAgain(_ addresses: [String] = []) {
        app.terminate()
        app.launchArguments = addresses.map { "voyage-browse=" + $0 }
        app.launch()
    }

    private func guideButton(_ identifier: String) -> XCUIElement {
        let button = app.buttons["guide." + identifier]
        XCTAssertTrue(button.waitForExistence(timeout: 8), "未找到指南按钮 " + identifier)
        return button
    }

    private func guidePicture(_ name: String) {
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }

    /// 从首页真实进入列表、重排、滚动、打开地点，再恢复只读弹层以及另一种阅读内容。
    func testGuideRestoration() {
        guideButton("open").tap()
        XCTAssertTrue(guideButton("place.lotus").isHittable)
        guideButton("order").tap()
        XCTAssertTrue(guideButton("place.arch").isHittable)
        browseAgain()
        XCTAssertTrue(guideButton("place.arch").isHittable)
        guideButton("order").tap()
        let list = app.scrollViews["guide.list"]
        XCTAssertTrue(list.waitForExistence(timeout: 6))
        let place = app.buttons["guide.place.longjing"]
        // 每次只移动不到半屏，避免不同尺寸屏幕的惯性滑动跳过目标。
        for _ in 0..<8 {
            if place.isHittable { break }
            let start = list.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.78))
            let end = list.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.42))
            start.press(forDuration: 0.08, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.25)
        }
        XCTAssertTrue(place.isHittable)
        XCTAssertFalse(app.buttons["guide.place.lotus"].isHittable)
        print("Before scroll relaunch", place.frame, list.frame)
        guidePicture("guide-scrolled")
        browseAgain()
        print("After scroll relaunch", place.frame, list.frame)
        guidePicture("guide-scrolled-restored")
        XCTAssertTrue(guideButton("place.longjing").isHittable)
        XCTAssertFalse(app.buttons["guide.place.lotus"].isHittable)
        guideButton("place.longjing").tap()
        guideButton("tips.longjing").tap()
        let title = guideButton("nearby.longjing").label
        XCTAssertFalse(title.isEmpty)
        guidePicture("guide-longjing")
        browseAgain()
        XCTAssertEqual(guideButton("nearby.longjing").label, title)
        guidePicture("guide-longjing-restored")
        guideButton("nearby.longjing").tap()
        XCTAssertTrue(guideButton("return.longjing").isHittable)
        browseAgain()
        guideButton("return.longjing").tap()
        guideButton("close.longjing").tap()
        guideButton("back.longjing").tap()
        XCTAssertTrue(guideButton("place.longjing").isHittable)
        guideButton("home").tap()
        XCTAssertTrue(app.buttons["journey.route"].waitForExistence(timeout: 5))
    }

    /// 显式浏览地址覆盖先前页面，重复或畸形的参数不能串到其他地点，也不能污染有效位置。
    func testGuideExplicitAddress() {
        let address = "v1.walk.longjing.longjing.tips"
        browseAgain(["v1.reverse.arch.arch.tips"])
        XCTAssertTrue(guideButton("nearby.arch").isHittable)
        browseAgain([address])
        XCTAssertTrue(guideButton("nearby.longjing").isHittable)
        XCTAssertFalse(app.buttons["guide.nearby.arch"].exists)
        for invalid in [[address, address], ["v1.walk.lotus.deleted.tips"], ["v1.walk..lotus"],
                        ["v1.walk.lotus/../arch"], [String(repeating: "a", count: 181)]] {
            browseAgain(invalid)
            XCTAssertTrue(app.buttons["journey.route"].waitForExistence(timeout: 5))
        }
        browseAgain()
        guideButton("close.longjing").tap()
        XCTAssertTrue(guideButton("tips.longjing").isHittable)
        browseAgain()
        XCTAssertFalse(app.buttons["guide.close.longjing"].exists)
        guideButton("back.longjing").tap()
        XCTAssertTrue(guideButton("place.longjing").isHittable)
        guideButton("home").tap()
        browseAgain()
        XCTAssertTrue(app.buttons["journey.route"].waitForExistence(timeout: 5))
    }
}

extension VoyageSmoke {
    /// 用固定拖动向量验证浮签，两颗按钮一起移动，起拖不会触发轻点。
    /// 验证点击透传与轻点行为时只开关工具，不进入任何提交或决定流程。
    func testRailMovesWithoutOpeningTools() {
        let pencil = app.buttons["loop.open"]
        let inbox = app.buttons["loop.inbox"]
        XCTAssertTrue(pencil.waitForExistence(timeout: 8))
        let initial = pencil.frame
        let gap = inbox.frame.minY - initial.minY
        let start = pencil.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        start.press(forDuration: 0.15, thenDragTo: start.withOffset(CGVector(dx: -90, dy: -160)))
        XCTAssertFalse(app.otherElements["loop.canvas"].exists)
        XCTAssertFalse(app.buttons["loop.dismiss"].exists)
        XCTAssertLessThan(pencil.frame.midX, initial.midX - 45)
        XCTAssertLessThan(pencil.frame.midY, initial.midY - 90)
        XCTAssertEqual(inbox.frame.minY - pencil.frame.minY, gap, accuracy: 1)
        XCTAssertTrue(app.frame.contains(pencil.frame) && app.frame.contains(inbox.frame))
        print("Moved pencil from \(initial) to \(pencil.frame)")
        interactionScreenshot("guide-rail-moved")
        // 工具关闭时空白区域继续透传给 SwiftUI。
        let day = app.buttons["journey.day.2"]
        day.tap()
        XCTAssertTrue(day.isSelected)
        let settled = pencil.frame
        inbox.tap()
        let dismiss = app.buttons["loop.dismiss"]
        XCTAssertTrue(dismiss.waitForExistence(timeout: 5))
        dismiss.tap()
        XCTAssertTrue(pencil.waitForExistence(timeout: 5))
        XCTAssertEqual(pencil.frame, settled)
        XCTAssertTrue(day.isSelected)
    }

    /// 点击冻结画面的真实业务按钮，自动选中后移动并缩放。全程仅放弃，不保存或发送。
    func testTapToSelectAndAdjust() {
        let route = app.buttons["journey.route"].frame
        let open = app.buttons["loop.open"]
        XCTAssertTrue(open.waitForExistence(timeout: 8))
        open.tap()
        let canvas = app.otherElements["loop.canvas"]
        XCTAssertTrue(canvas.waitForExistence(timeout: 5))
        let origin = app.coordinate(withNormalizedOffset: .zero)
        origin.withOffset(CGVector(dx: route.midX, dy: route.midY)).tap()
        let box = app.otherElements["loop.selection"]
        let match = app.staticTexts["loop.match"]
        XCTAssertTrue(box.waitForExistence(timeout: 5))
        XCTAssertTrue(match.waitForExistence(timeout: 5))
        print("Tapped element = " + match.label)
        XCTAssertTrue(match.label.contains("journey.route"))
        XCTAssertTrue(match.label.contains("JournalView.swift:"))
        XCTAssertFalse(match.label.contains("/"))
        let first = box.frame
        XCTAssertTrue(first.contains(CGPoint(x: route.midX, y: route.midY)))
        interactionScreenshot("guide-tap-source")
        // 将选区移开原按钮，卡片需要重新命中。保留原来选择的提问模式，避免重新创建输入卡。
        let mode = app.segmentedControls["loop.mode"]
        XCTAssertTrue(mode.buttons["修复"].isSelected)
        mode.buttons["提问"].tap()
        XCTAssertTrue(mode.buttons["提问"].isSelected)
        XCTAssertEqual(app.buttons["loop.save"].label, "保存草稿")
        XCTAssertEqual(app.buttons["loop.sendNow"].label, "立即发送给 Codex")
        let start = origin.withOffset(CGVector(dx: first.midX, dy: first.midY))
        start.press(forDuration: 0.15, thenDragTo: start.withOffset(CGVector(dx: 0, dy: -125)))
        let moved = box.frame
        XCTAssertLessThan(moved.midY, first.midY - 80)
        XCTAssertEqual(moved.width, first.width, accuracy: 1)
        XCTAssertEqual(moved.height, first.height, accuracy: 1)
        XCTAssertFalse(match.label.contains("journey.route"))
        let grip = origin.withOffset(CGVector(dx: moved.maxX - 2, dy: moved.maxY - 2))
        grip.press(forDuration: 0.15, thenDragTo: grip.withOffset(CGVector(dx: -36, dy: 24)))
        let resized = box.frame
        XCTAssertLessThan(resized.width, moved.width - 15)
        XCTAssertGreaterThan(resized.height, moved.height + 10)
        XCTAssertEqual(resized.minX, moved.minX, accuracy: 1)
        XCTAssertEqual(resized.minY, moved.minY, accuracy: 1)
        XCTAssertTrue(app.staticTexts["仅回答当前问题，不修改代码"].exists)
        XCTAssertTrue(mode.buttons["提问"].isSelected)
        print("Selection first = \(first) moved = \(moved) resized = \(resized)")
        interactionScreenshot("guide-adjusted")
        app.buttons["loop.discard"].tap()
        XCTAssertTrue(box.waitForNonExistence(timeout: 5))
        app.buttons["loop.close"].tap()
        XCTAssertTrue(open.waitForExistence(timeout: 5))
        // 冻结时的点按不应触发底层路线按钮。
        XCTAssertFalse(app.buttons["journey.close"].exists)
        XCTAssertTrue(app.buttons["journey.route"].isHittable)
    }

    /// 独立扩展也可作为测试文件单独编译，不依赖其他文件的私有方法。
    private func interactionScreenshot(_ title: String) {
        let photo = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        photo.name = title
        photo.lifetime = .keepAlways
        add(photo)
    }
}

extension VoyageSmoke {
    /// 在实际行程表与地点对话框叠加的情况下，前景按钮必须指向自己的 Swift 源码，
    /// 不能误选同一位置的背景列表项。只检查并放弃，始终由本人在真机发送和验收。
    func testSheetSource() {
        // 固定指南浏览地址。列表顶部是柳浪闻莺，详情是龙井村，
        // 不能把滚动锚点误当成当前业务实体，也不能回到其他地点的同名贴士。
        browseAgain(["v1.walk.willow.longjing.tips"])
        let nearby = guideButton("nearby.longjing")
        XCTAssertEqual(nearby.label, "探索周边")
        let point = CGPoint(x: nearby.frame.midX, y: nearby.frame.midY)
        screenshot("guide-guide-recovered")
        let pencil = app.buttons["loop.open"]
        XCTAssertTrue(pencil.waitForExistence(timeout: 6))
        pencil.tap()
        XCTAssertTrue(app.otherElements["loop.canvas"].waitForExistence(timeout: 5))
        app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: point.x, dy: point.y)).tap()
        let label = app.staticTexts["loop.match"]
        XCTAssertTrue(label.waitForExistence(timeout: 5))
        print("Sheet element = " + label.label)
        XCTAssertTrue(label.label.contains("guide.nearby.longjing"))
        XCTAssertTrue(label.label.contains("JournalView.swift:"))
        screenshot("guide-mark-sheet")
        app.buttons["loop.discard"].tap()
        app.buttons["loop.close"].tap()
        XCTAssertTrue(nearby.waitForExistence(timeout: 5))
        // 验收后的标题和颜色已改变，入口仍须就地切换阅读内容并支持返回。
        nearby.tap()
        guideButton("return.longjing").tap()
        XCTAssertEqual(guideButton("nearby.longjing").label, "探索周边")
    }
}

extension VoyageSmoke {
    /// 使用当前设备布局重建真机框选的相对位置。选框底边越过列表 5.33 pt，
    /// 备注卡应展示标题的无标识 Text，而不是首张地点卡片的地址。测试完直接放弃。
    func testTitleAboveList() throws {
#if targetEnvironment(simulator)
        browseAgain(["v1.walk.longjing"])
        let title = app.staticTexts["杭州漫步"]
        let list = app.scrollViews["guide.list"]
        XCTAssertTrue(title.waitForExistence(timeout: 8))
        XCTAssertTrue(list.waitForExistence(timeout: 5))
        let bounds = title.frame
        let top = list.frame.minY
        XCTAssertLessThan(bounds.midY, top)
        let origin = app.coordinate(withNormalizedOffset: .zero)
        let start = origin.withOffset(CGVector(dx: max(1, bounds.minX - 8), dy: bounds.minY - 12))
        let end = origin.withOffset(CGVector(dx: bounds.maxX + 10, dy: top + 5.33))
        app.buttons["loop.open"].tap()
        XCTAssertTrue(app.otherElements["loop.canvas"].waitForExistence(timeout: 5))
        start.press(forDuration: 0.15, thenDragTo: end)
        let match = app.staticTexts["loop.match"]
        XCTAssertTrue(match.waitForExistence(timeout: 5))
        let selected = app.otherElements["loop.selection"].frame
        XCTAssertGreaterThan(selected.maxY, top)
        XCTAssertTrue(match.label.contains("Text（无标识）") && match.label.contains("JournalView.swift:"))
        XCTAssertFalse(match.label.contains("guide.place"))
        print("Title above list = " + match.label.replacingOccurrences(of: "\n", with: " "))
        screenshot("pages-title-above-list")
        app.buttons["loop.discard"].tap()
        app.buttons["loop.close"].tap()
#else
        throw XCTSkip("只在独立模拟器复验原框选几何")
#endif
    }

    /// 两行共用同一个 SwiftUI 声明。点击名称和副标题必须能区分声明，
    /// 换行后相同声明不能因为存在复用行而整体降级成父按钮。全程放弃标注。
    func testDynamicPlace() throws {
#if targetEnvironment(simulator)
        browseAgain(["v1.walk.longjing"])
        var lines = [String]()
        let pencil = app.buttons["loop.open"]
        for (place, offset) in [("longjing", -12), ("longjing", 12), ("creek", -12)] {
            let row = guideButton("place." + place)
            XCTAssertTrue(row.isHittable)
            let point = CGVector(dx: row.frame.minX + 97, dy: row.frame.midY + CGFloat(offset))
            XCTAssertTrue(pencil.waitForExistence(timeout: 5))
            pencil.tap()
            let canvas = app.otherElements["loop.canvas"]
            XCTAssertTrue(canvas.waitForExistence(timeout: 5))
            app.coordinate(withNormalizedOffset: .zero).withOffset(point).tap()
            let match = app.staticTexts["loop.match"]
            XCTAssertTrue(match.waitForExistence(timeout: 5))
            let label = match.label
            print("Dynamic place \(place) \(offset) = " + label.replacingOccurrences(of: "\n", with: " "))
            screenshot("row-\(place)-\(offset)")
            XCTAssertTrue(label.contains("Text（动态行）") && label.contains("JournalView.swift:"))
            lines.append(try XCTUnwrap(label.components(separatedBy: "JournalView.swift:").last))
            app.buttons["loop.discard"].tap()
            app.buttons["loop.close"].tap()
            XCTAssertTrue(canvas.waitForNonExistence(timeout: 5))
        }
        XCTAssertEqual(lines[0], lines[2])
        XCTAssertNotEqual(lines[0], lines[1])
#else
        throw XCTSkip("仅在专用模拟器检查动态行")
#endif
    }

    /// 专用模拟器上的两页草稿测试。仅保存本地草稿和切换选择，不点击发送或验收。
    /// 即使开发者在 Xcode 误选真机也不进入本用例。
    func testTwoPageDrafts() throws {
#if targetEnvironment(simulator)
        // 复验使用同一个滚动锚点和地点，避免只在列表顶部
        // 测试时掩盖标题紧邻首个可见卡片的情况。旧文案保留在独立的演练快照中。
        let pages = [("v1.walk.longjing", "杭州漫步", "List title"),
                     ("v1.walk.longjing.longjing", "漫步手记", "Detail title")]
        for (index, entry) in pages.enumerated() {
            browseAgain([entry.0])
            let target = app.staticTexts[entry.1]
            XCTAssertTrue(target.waitForExistence(timeout: 8))
            let point = CGPoint(x: target.frame.midX, y: target.frame.midY)
            app.buttons["loop.open"].tap()
            XCTAssertTrue(app.otherElements["loop.canvas"].waitForExistence(timeout: 5))
            app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: point.x, dy: point.y)).tap()
            let match = app.staticTexts["loop.match"]
            XCTAssertTrue(match.waitForExistence(timeout: 5))
            print("Page \(index+1) = " + match.label.replacingOccurrences(of: "\n", with: " "))
            screenshot("pages-source-\(index+1)")
            // 验证的是标题本身，任一相邻的显式 ID 或其他 Swift 源文件都不满足要求。
            XCTAssertTrue(match.label.contains("Text（无标识）") && match.label.contains("JournalView.swift:"))
            let note = app.textViews["loop.note"]
            note.tap()
            note.typeText(entry.2)
            app.buttons["loop.save"].tap()
            XCTAssertTrue(app.buttons["loop.open"].waitForExistence(timeout: 6))
        }
        app.buttons["loop.inbox"].tap()
        let summary = app.staticTexts["loop.selectionSummary"]
        XCTAssertTrue(summary.waitForExistence(timeout: 6))
        // 多轮回归保留原草稿，不同滚动锚点会形成额外页面。勾选只保留刚刚新建的
        // 两条，不能把整个历史收件箱当作本次选择。超过上限时默认不选，只需勾选前两项。
        let allDrafts = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "loop.select.")).count
        XCTAssertGreaterThanOrEqual(allDrafts, 2)
        let selectionCount = summary.label.hasPrefix("已选 0/") ? 2 : allDrafts
        for index in (0..<selectionCount).reversed() {
            let button = app.buttons["loop.select.\(index)"]
            if button.isSelected != (index < 2) { button.tap() }
        }
        XCTAssertTrue(summary.label.hasPrefix("已选 2/"))
        print("Selected = " + summary.label)
        screenshot("pages-drafts")
        XCTAssertTrue(summary.label.contains("2 页"))
        let toggle = app.buttons["loop.select.0"]
        let original = summary.label
        toggle.tap()
        XCTAssertTrue(summary.label.hasPrefix("已选 1/") && summary.label.contains("1 页"))
        toggle.tap()
        XCTAssertEqual(summary.label, original)
        app.buttons["loop.dismiss"].tap()
#else
        throw XCTSkip("仅在独立模拟器检查本地草稿")
#endif
    }

    /// 传入同一个非首行锚点时，直接看列表与从详情返回的落点应一致。
    func testNonInitialAnchor() {
        let first = "v1.walk.longjing"
        for address in [first, first + ".longjing"] {
            browseAgain([address])
            if address != first { guideButton("back.longjing").tap() }
            let row = guideButton("place.longjing")
            let list = app.scrollViews["guide.list"]
            print("Anchor", address, "list",list.frame,"longjing",row.frame)
            screenshot("guide-anchor-" + address)
            XCTAssertTrue(row.isHittable)
            XCTAssertLessThanOrEqual(abs(row.frame.minY - list.frame.minY), 4)
        }
    }
}
