public struct Book: Identifiable {
    public let id: String
    public let title: String
    public let section: String
    public let symbol: String
    public let excerpt: String

    // 仅使用随包数据，恢复页面时无须联网或写入书架。
    public static let shelf = [
        Book(id: "tide", title: "潮汐来信", section: "自然随笔", symbol: "water.waves",
             excerpt: "潮水退去以后，沙洲露出一条浅浅的路。沿着贝壳的纹理走，可以一直走到白色灯塔的脚下。"),
        Book(id: "fog", title: "雾中的灯塔", section: "旅行手札", symbol: "light.beacon.max",
             excerpt: "我们坐在防波堤上，听远处的汽笛。雾把灯塔藏了起来，光却一圈圈越过我们。"),
        Book(id: "map", title: "群岛图鉴", section: "地理志", symbol: "map",
             excerpt: "每个小岛都在海图上留下一枚指纹。连接它们的虚线，是一条条乘风的航路。"),
        Book(id: "whale", title: "深蓝以南", section: "海洋生物", symbol: "fish",
             excerpt: "南下的船擦过洋流，在午后遇见迁徙的鲸群。水面倏地亮起，又缓缓暗下。")
    ]
}
