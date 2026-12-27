// verify_guide.py 在本文件前拼入真实的 GuidePlace、GuideVisit 定义。
// 测试只调用地址编码和解码，不调用读取启动参数或持久化浏览记录的方法。
private var addresses = Set<String>()

private func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

private func verifyAddress(_ visit: GuideVisit, expected: String) {
    let address = visit.address
    guard address == expected, (1...180).contains(address.utf8.count) else {
        fail("地址格式与既有版本不兼容，期望 \(expected)，实际 \(address)")
    }
    guard addresses.insert(address).inserted else { fail("不同浏览状态使用同一地址 \(address)") }
    guard let result = GuideVisit.decode(address), result.address == address,
          result.order == visit.order, result.anchor == visit.anchor,
          result.selected == visit.selected, result.panel == visit.panel else {
        fail("恢复后浏览状态不一致 \(address)")
    }
}

// 只固定历史编号集合，允许文案变化和地点重排。改名或删除编号会令已有地址失效。
let knownIDs: Set<String> = [
    "lotus", "solitude", "causeway", "bridge", "willow", "pagoda", "fish", "bamboo", "longjing",
    "creek", "osmanthus", "spring", "museum", "street", "hall", "canal", "wharf", "arch"
]
guard Set(GuidePlace.places.map(\.id)) == knownIDs else {
    fail("地点编号发生变化，请核对历史浏览地址的兼容性")
}

// 固定版本和各层取值，防止同时修改编码器与解码器后，历史地址失效却仍能通过往返测试。
// 顶部可见行与点开的地点相互独立，必须覆盖两者不同的情况。
verifyAddress(GuideVisit(), expected: "v1.home")
for (order, token) in [(GuideVisit.Order.walk, "walk"), (.reverse, "reverse")] {
    for row in GuidePlace.places {
        let list = "v1.\(token).\(row.id)"
        verifyAddress(GuideVisit(order: order, anchor: row.id), expected: list)
        for place in GuidePlace.places {
            let detail = list + "." + place.id
            var visit = GuideVisit(order: order, anchor: row.id, selected: place)
            verifyAddress(visit, expected: detail)
            visit.panel = .tips
            verifyAddress(visit, expected: detail + ".tips")
            visit.panel = .nearby
            verifyAddress(visit, expected: detail + ".nearby")
        }
    }
}

// 首页 1 种，加上 2 种排序、18 个锚点各自对应的列表及 18 个地点的三种详情状态。
guard addresses.count == 1_981 else { fail("有效地址覆盖数量异常，当前为 \(addresses.count)") }
let invalidAddresses = [
    "", "v1", "v2.home", "v1.walk.lotus.", "v1.walk.longjing.deleted.tips",
    "v1.walk.Lotus", "v1.walk./", "v1.walk.lotus.龙井村", "v1.walk.lotus.lotus.booking",
    "v1.walk.lotus.lotus.tips.more", String(repeating: "a", count: 181)
]
for input in invalidAddresses where GuideVisit.decode(input) != nil {
    fail("错误接受无效地址 \(input.debugDescription)")
}
print("旅行指南验证通过，\(addresses.count) 种地址唯一且可还原，\(invalidAddresses.count) 种无效输入均已拒绝。")
