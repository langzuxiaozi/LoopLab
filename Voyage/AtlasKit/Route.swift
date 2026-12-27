/// 站点数据保存在独立模块。界面按当日时间标识行程，不依赖屏幕坐标。
public struct Stop: Identifiable {
    public let time: String
    public let name: String
    public let detail: String
    public let symbol: String
    public var id: String { time }
}

public struct Route: Identifiable {
    public let id: Int
    public let title: String
    public let stops: [Stop]

    public static let days = [
        Route(id: 1, title: "沿湖漫步", stops: [
            Stop(time: "08:30", name: "曲院风荷", detail: "杨公堤入口，湖畔散步  ·  1 小时", symbol: "leaf.fill"),
            Stop(time: "11:00", name: "湖滨小馆", detail: "尝一碗片儿川  ·  1 小时", symbol: "fork.knife"),
            Stop(time: "15:30", name: "三潭印月", detail: "乘船到湖心小岛  ·  2 小时", symbol: "sailboat.fill")
        ]),
        Route(id: 2, title: "山间寻茶", stops: [
            Stop(time: "09:00", name: "龙井村", detail: "茶田徒步  ·  2 小时", symbol: "mountain.2.fill"),
            Stop(time: "12:00", name: "山里茶寮", detail: "午餐与新茶  ·  1 小时", symbol: "cup.and.saucer.fill"),
            Stop(time: "14:30", name: "九溪烟树", detail: "沿溪水探访秘境  ·  2 小时", symbol: "tree.fill")
        ]),
        Route(id: 3, title: "巷陌拾光", stops: [
            Stop(time: "09:00", name: "中国美术学院", detail: "设计展览  ·  1 小时", symbol: "building.columns.fill"),
            Stop(time: "11:30", name: "南宋御街", detail: "寻找传统点心  ·  1 小时", symbol: "takeoutbag.and.cup.and.straw.fill"),
            Stop(time: "15:00", name: "小河直街", detail: "寄出一张明信片  ·  1 小时", symbol: "envelope.fill")
        ])
    ]
}
