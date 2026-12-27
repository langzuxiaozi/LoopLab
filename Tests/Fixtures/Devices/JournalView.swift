import SwiftUI
import AtlasKit
import WeatherNote
import TripCalendar

extension Color {
    /// 统一把设计稿中的 24 位色值转换为 sRGB 颜色，避免混用不同的透明度基准。
    init(rgb: UInt32) {
        self.init(.sRGB, red: Double((rgb >> 16) & 255) / 255,
                  green: Double((rgb >> 8) & 255) / 255, blue: Double(rgb & 255) / 255, opacity: 1)
    }

    static let ink = Color(rgb: 0x143B3D)
    static let pine = Color(rgb: 0x106D61)
    static let paper = Color(rgb: 0xFAF8F2)
    static let fog = Color(rgb: 0x677C78)
}

struct JournalView: View {
    @State private var selectedDay = 1
    @State private var bookmarked = false
    @State private var itinerary: Route?
    @State private var selectedStop: Stop?
    @State private var visit = GuideVisit.restore()

    var body: some View {
        Group {
            if visit.anchor != nil {
                TravelGuide(visit: $visit)
            } else {
                journal
            }
        }
        .preferredColorScheme(.light)
        // 只记录旅行指南的浏览位置。首页切日期、收藏和打开行程都不产生浏览记录。
        .onChange(of: visit.address) { _, _ in visit.save() }
    }

    private var journal: some View {
        VStack(spacing: 0) {
            header
            // 通过稳定的日期标识查找行程，空数据时不对数组做强制索引。
            if let day = Route.days.first(where: { $0.id == selectedDay }) {
                ScrollView {
                    VStack(spacing: 20) {
                        postcard(day)
                        dayPicker
                        schedule(day)
                    }
                    .padding(.horizontal, 20)
                    .padding(.bottom, 20)
                }
                .scrollIndicators(.hidden)
                startButton(day)
            } else {
                ContentUnavailableView("行程尚未安排", systemImage: "map")
            }
        }
        .background(Color.paper.ignoresSafeArea())
        .foregroundStyle(Color.ink)
        .sheet(item: $itinerary) { day in
            VStack(alignment: .leading, spacing: 22) {
                HStack {
                    Text(day.title).font(.title2.bold())
                    Spacer()
                    Button("完成") { itinerary = nil }.accessibilityIdentifier("journey.close")
                }
                ForEach(day.stops) { stop in
                    Label("\(stop.time)   \(stop.name)", systemImage: stop.symbol)
                }
            }
            .padding(26)
            .presentationDetents([.medium])
            .presentationDragIndicator(.visible)
        }
        .alert(selectedStop?.name ?? "", isPresented: Binding(
            get: { selectedStop != nil }, set: { if !$0 { selectedStop = nil } }
        )) {
            Button("知道了", role: .cancel) { selectedStop = nil }
        } message: {
            Text(selectedStop?.detail ?? "")
        }
    }

    private var header: some View {
        HStack(spacing: 10) {
            Image(systemName: "location.north.circle.fill")
                .font(.system(size: 29)).foregroundStyle(Color.pine)
            Text("行旅手记").font(.system(size: 24, weight: .bold, design: .serif))
            Spacer(minLength: 0)
            Button {
                visit = .firstPage
            } label: {
                Text("旅行指南").font(.subheadline.weight(.semibold))
                    .lineLimit(1).minimumScaleFactor(0.8)
                    .padding(.horizontal, 13).frame(minHeight: 44)
                    .foregroundStyle(Color.pine).background(.white, in: Capsule())
            }
            .accessibilityIdentifier("guide.open")
            Button {
                bookmarked.toggle()
            } label: {
                Image(systemName: bookmarked ? "bookmark.fill" : "bookmark")
                    .font(.system(size: 18, weight: .medium))
                    .frame(width: 44, height: 44).background(.white, in: Circle())
            }
            .accessibilityLabel(bookmarked ? "取消收藏" : "收藏行程")
            .accessibilityIdentifier("journey.bookmark")
        }
        .padding(.horizontal, 20).padding(.vertical, 12)
    }

    private func postcard(_ day: Route) -> some View {
        // 温度和图标来自本地 Pod；内容稳定，离线时仍可翻阅三天计划。
        let weather = Forecast(day: day.id)
        return ZStack(alignment: .leading) {
            LakeScene()
            LinearGradient(colors: [Color.ink.opacity(0.78), .clear],
                           startPoint: .leading, endPoint: UnitPoint(x: 0.66, y: 0.5))
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Image(systemName: weather.symbol).foregroundStyle(Color(rgb: 0xFFE5AF))
                    Text("\(weather.temperature)°C").monospacedDigit()
                }
                .font(.subheadline.weight(.semibold))
                Spacer()
                Text("HANGZHOU").font(.caption.bold()).tracking(3)
                Text("杭州").font(.system(size: 43, weight: .bold, design: .serif))
                Text("西湖之畔  ·  三日小旅行").font(.subheadline.weight(.medium))
            }
            .foregroundStyle(.white).padding(22)
        }
        .frame(height: 204)
        .clipShape(RoundedRectangle(cornerRadius: 25, style: .continuous))
    }

    private var dayPicker: some View {
        HStack(spacing: 8) {
            ForEach(Route.days) { day in
                let chosen = day.id == selectedDay
                Button {
                    selectedDay = day.id
                } label: {
                    VStack(spacing: 4) {
                        Text("第 \(day.id) 天").font(.headline)
                        // 实际日期由 Swift Package 根据出发日计算。
                        Text(DayLabel.title(for: day.id)).font(.caption).opacity(0.83)
                    }
                    .frame(maxWidth: .infinity).padding(.vertical, 12)
                    .foregroundStyle(chosen ? .white : Color.fog)
                    .background(chosen ? Color.pine : Color.white, in: RoundedRectangle(cornerRadius: 16))
                }
                .accessibilityIdentifier("journey.day.\(day.id)")
                .accessibilityAddTraits(chosen ? .isSelected : [])
            }
        }
        .buttonStyle(.plain)
    }

    private func schedule(_ day: Route) -> some View {
        VStack(spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text(day.title).font(.system(size: 22, weight: .bold, design: .serif))
                Spacer()
                Text("\(day.stops.count) 个地点").font(.subheadline).foregroundStyle(Color.fog)
            }
            // 由独立的 AtlasKit 框架提供所有站点，按钮以时间为稳定标识。
            ForEach(day.stops) { stop in
                Button {
                    selectedStop = stop
                } label: {
                    HStack(spacing: 12) {
                        Text(stop.time).font(.subheadline.monospacedDigit().weight(.semibold))
                        Image(systemName: stop.symbol).font(.body)
                            .foregroundStyle(Color.pine).frame(width: 40, height: 40)
                            .background(Color(rgb: 0xE4F1E9), in: Circle())
                        VStack(alignment: .leading, spacing: 4) {
                            Text(stop.name).font(.headline)
                            Text(stop.detail).font(.caption).foregroundStyle(Color.fog)
                        }
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right").font(.caption.bold()).foregroundStyle(Color.fog)
                    }
                    .padding(.horizontal, 14).padding(.vertical, 13)
                    .background(.white, in: RoundedRectangle(cornerRadius: 18))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("journey.stop.\(stop.time)")
            }
        }
    }

    private func startButton(_ day: Route) -> some View {
        Button {
            itinerary = day
        } label: {
            HStack(spacing: 10) {
                Image(systemName: "map.fill")
                // “今日”指行程中当前选中的一天，与点击后展示的日程一致。
                Text("今日行程")
                Image(systemName: "arrow.right")
            }
            .font(.headline).foregroundStyle(.white)
            .frame(maxWidth: .infinity, minHeight: 56)
            // 仅行程按钮使用深橙色，确保白色标题和图标清晰，日期选中态仍沿用松绿色。
            .background(Color(rgb: 0xC45100), in: Capsule())
        }
        .accessibilityIdentifier("journey.route")
        .padding(.horizontal, 20).padding(.vertical, 12)
    }
}

/// 指南中的地点独立于某一天的计划。同一个地方可以多次出现在行程中，
/// 因此浏览地址使用不可变的地点编号，不使用显示顺序、预约时间、名称或数组下标。
private struct GuidePlace: Identifiable, Hashable {
    let id: String
    let name: String
    let symbol: String
    let walk: String
    let tip: String
    let nearby: String

    private init(_ id: String, _ name: String, _ symbol: String, _ walk: String,
                 _ tip: String, _ nearby: String) {
        self.id = id
        self.name = name
        self.symbol = symbol
        self.walk = walk
        self.tip = tip
        self.nearby = nearby
    }

    static let places = [
        GuidePlace("lotus", "曲院风荷", "leaf.fill", "荷塘与木栈道",
                   "清晨从杨公堤一侧入园，绕着荷塘走一圈。站在木桥上，能看到水鸟从叶间掠过。", "沿北山街往东，去岳湖边看看往来的小船。"),
        GuidePlace("solitude", "孤山", "book.closed.fill", "山脚读一段西湖史",
                   "穿过山脚的庭院，再登石阶看湖。山路很短，留点时间给沿途的碑刻。", "湖边的平湖秋月适合坐下来，等一阵风。"),
        GuidePlace("causeway", "白堤", "figure.walk", "在两片湖水之间散步",
                   "背对孤山向东，跟着柳树的影子慢慢走。沿途开阔，晴天记得带一顶帽子。", "到断桥后右转，沿湖向少年宫方向散步。"),
        GuidePlace("bridge", "断桥", "water.waves", "桥上看远山",
                   "试着在日落前过桥，回望宝石山。桥上行人多，拍照时请给身后的人留出通道。", "沿北山街往西，找一张面湖的长椅休息。"),
        GuidePlace("willow", "柳浪闻莺", "bird.fill", "沿着鸟鸣走进绿荫",
                   "从湖边拐进林间步道，收起耳机听听鸟鸣。春天可以一路找到新抽芽的柳枝。", "向南走到长桥，傍晚能看到湖对岸的塔影。"),
        GuidePlace("pagoda", "雷峰塔", "sun.horizon.fill", "从高处看落日",
                   "午后登塔，靠窗一侧能看到苏堤和湖心小岛。计划看夕阳时，先留意当天开放时间。", "下塔后去南屏山脚散步，听山林里的钟声。"),
        GuidePlace("fish", "花港观鱼", "fish.fill", "池畔看红鱼",
                   "站在曲桥边看鱼群转向，池畔还有一条安静的小径。请勿向水中投食。", "从东门出发，顺着苏堤的第一座桥走向湖心。"),
        GuidePlace("bamboo", "云栖竹径", "wind", "竹林深处的清风",
                   "沿石板路走进竹林，雨后的青苔很美。山间湿滑，穿双防滑的平底鞋。", "回程前在入口附近的茶园边看一看层叠的茶垄。"),
        GuidePlace("longjing", "龙井村", "cup.and.saucer.fill", "茶田间寻一杯春天",
                   "沿村里的石阶向上，茶垄在山坡上排成弧线。早上光线柔和，在步道边就能拍到整片茶园。", "顺着村边的山路向南，九溪的溪水会一路伴着你。雨后留心石面湿滑。"),
        GuidePlace("creek", "九溪烟树", "drop.fill", "听山谷里的溪水",
                   "树荫下的小路与溪水相伴，带好饮用水。雨天请沿正式步道行走。", "回程沿路寻找村口的小茶铺，坐下来喝杯热茶。"),
        GuidePlace("osmanthus", "满觉陇", "tree.fill", "秋日的桂花香",
                   "秋天沿山路走进村落，桂花落在院墙和石阶上。避开午后的车流会更自在。", "上满觉陇一带有不少茶座，可以尝一碗桂花甜汤。"),
        GuidePlace("spring", "虎跑泉", "mountain.2.fill", "古树下听泉",
                   "循着泉声走一段缓坡，树荫下比湖边凉爽。带件薄外套，方便在山里多坐一会儿。", "在山脚换个方向，继续去南山路看临湖风景。"),
        GuidePlace("museum", "中国美术学院", "building.columns.fill", "看一场设计展",
                   "出发前查看当日展览和预约信息。若馆内闭展，也可以欣赏南山路上的建筑。", "从南山路往湖边走，在柳浪闻莺的草坪旁休息。"),
        GuidePlace("street", "南宋御街", "takeoutbag.and.cup.and.straw.fill", "街巷里的老味道",
                   "别急着走完长街，留心两侧铺面的木窗。拐进支巷，试试现蒸的杭州糕点。", "沿河坊街向西走，可以在吴山脚下歇歇脚。"),
        GuidePlace("hall", "河坊街", "storefront.fill", "老字号的木招牌",
                   "抬头看看老店的门楣和匾额。附近小巷通向居民区，拍照时记得保持安静。", "沿大井巷慢慢上坡，看看白墙间的屋檐。"),
        GuidePlace("canal", "小河直街", "envelope.fill", "寄出一张明信片",
                   "顺着运河边的老街找到喜欢的纸品店，写几句旅途里的小事，寄给未来的自己。", "走到小河公园，看看旧厂房和运河岸边的新绿。"),
        GuidePlace("wharf", "桥西直街", "ferry.fill", "沿运河看老码头",
                   "沿河道散步，经过老仓库和码头。想参观手工艺展馆，可以提前查好开放时间。", "沿岸走到拱宸桥，看看石桥下的水纹。"),
        GuidePlace("arch", "拱宸桥", "camera.fill", "石拱桥上的晚霞",
                   "傍晚站在岸边取景，让桥拱和倒影组成一个圆。桥面较陡，过桥时留意台阶。", "去桥西的沿河老街散步，在小店里结束这段旅程。")
    ]
}

/// 单窗口应用只保留最后一个可浏览的位置，不记录交互步骤或写入动作。
/// 版本、排序、顶部地点、详情地点、弹层由浅入深排列。例 v1.walk.lotus.lotus.tips。
private struct GuideVisit {
    enum Order: String { case walk, reverse }
    enum Panel: String { case tips, nearby }
    private static let key = "VoyageBrowseV1"

    var order: Order = .walk
    var anchor: String?
    var selected: GuidePlace?
    var panel: Panel?

    static var firstPage: Self { Self(anchor: GuidePlace.places.first?.id) }

    var address: String {
        guard let anchor else { return "v1.home" }
        let list = "v1.\(order.rawValue).\(anchor)"
        guard let selected else { return list }
        return list + "." + selected.id + (panel.map { "." + $0.rawValue } ?? "")
    }

    /// 输入只允许已知业务状态和当前仍存在的地点。缺失地点或异常层级不能打开别处的详情。
    static func decode(_ value: String) -> Self? {
        guard (1...180).contains(value.utf8.count), value.utf8.allSatisfy({ byte in
            switch byte {
            case 48...57, 65...90, 97...122, 45, 46, 95, 126: return true
            default: return false
            }
        }) else { return nil }
        if value == "v1.home" { return Self() }
        let fields = value.split(separator: ".", omittingEmptySubsequences: false).map(String.init)
        guard (3...5).contains(fields.count), fields[0] == "v1", let order = Order(rawValue: fields[1]),
              GuidePlace.places.contains(where: { $0.id == fields[2] }) else { return nil }
        var visit = Self(order: order, anchor: fields[2])
        if fields.count >= 4 {
            guard let place = GuidePlace.places.first(where: { $0.id == fields[3] }) else { return nil }
            visit.selected = place
        }
        if fields.count == 5 {
            guard let panel = Panel(rawValue: fields[4]) else { return nil }
            visit.panel = panel
        }
        return visit
    }

    static func restore() -> Self {
        let prefix = "voyage-browse="
        let requests = ProcessInfo.processInfo.arguments.dropFirst().filter { $0.hasPrefix(prefix) }
        if let request = requests.first {
            // 显式打开优先于上次浏览。重复或无效参数仅显示首页，不清除之前的有效位置。
            guard requests.count == 1, let visit = decode(String(request.dropFirst(prefix.count))) else {
                return Self()
            }
            visit.save()
            return visit
        }
        return UserDefaults.standard.string(forKey: key).flatMap(decode) ?? Self()
    }

    func save() {
        // scrollPosition 只在滚动锚点换行时刷新，已保存的同一地址无需再次写入。
        let defaults = UserDefaults.standard
        if defaults.string(forKey: Self.key) != address {
            defaults.set(address, forKey: Self.key)
        }
    }
}

private struct TravelGuide: View {
    @Binding var visit: GuideVisit

    // 使用稳定的地点编号重建列表，重排只影响展示顺序，不改变详情指向。
    private var places: [GuidePlace] {
        visit.order == .walk ? GuidePlace.places : Array(GuidePlace.places.reversed())
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                HStack(spacing: 12) {
                    Button {
                        visit = GuideVisit()
                    } label: {
                        Image(systemName: "chevron.left").frame(width: 44, height: 44)
                            .background(.white, in: Circle())
                    }
                    .accessibilityLabel("返回手记")
                    .accessibilityIdentifier("guide.home")
                    Text("旅行指南").font(.system(size: 23, weight: .bold, design: .serif))
                    Spacer()
                    Button {
                        visit.order = visit.order == .walk ? .reverse : .walk
                        visit.anchor = places.first?.id
                    } label: {
                        Label(visit.order == .walk ? "倒序" : "正序", systemImage: "arrow.up.arrow.down")
                            .font(.subheadline.weight(.semibold))
                            .padding(.horizontal, 13).frame(minHeight: 44).background(.white, in: Capsule())
                    }
                    .accessibilityIdentifier("guide.order")
                }
                .padding(.horizontal, 20).padding(.vertical, 12)
                HStack {
                    // 列表标题固定为“杭州漫步”，右侧风景数量仍由地点数据计算。
                    Text("杭州漫步").font(.headline)
                    Spacer()
                    Text("\(places.count) 处风景").font(.subheadline)
                }
                .foregroundStyle(Color.fog).padding(.horizontal, 24).padding(.vertical, 10)
                // 初始导航直接在详情时，背后的列表尚无可滚动范围。等根页面真正出现，
                // 再把保存的稳定 ID 交给滚动容器。排序和屏幕尺寸变化都无需换算像素。
                ScrollViewReader { reader in
                    guideList
                        .onAppear {
                            if let anchor = visit.anchor {
                                reader.scrollTo(anchor, anchor: .top)
                            }
                        }
                        .onChange(of: visit.selected?.id) { _, selected in
                            if selected == nil, let anchor = visit.anchor {
                                reader.scrollTo(anchor, anchor: .top)
                            }
                        }
                }
            }
            .background(Color.paper.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
            .navigationDestination(item: $visit.selected) { place in
                GuideDetail(place: place, visit: $visit)
                    .toolbar(.hidden, for: .navigationBar)
            }
        }
        .tint(Color.pine)
        .foregroundStyle(Color.ink)
    }

    private var guideList: some View {
        ScrollView {
            LazyVStack(spacing: 12) {
                ForEach(places) { place in
                    Button {
                        visit.selected = place
                    } label: {
                        HStack(spacing: 15) {
                            Image(systemName: place.symbol).font(.title3)
                                .frame(width: 50, height: 56)
                                .foregroundStyle(Color.pine)
                                .background(Color(rgb: 0xE4F1E9), in: RoundedRectangle(cornerRadius: 16))
                            VStack(alignment: .leading, spacing: 5) {
                                Text(place.name).font(.headline)
                                Text(place.walk).font(.subheadline).foregroundStyle(Color.fog)
                            }
                            Spacer(minLength: 0)
                            Image(systemName: "chevron.right").font(.footnote.weight(.bold))
                                .foregroundStyle(Color.fog)
                        }
                        .padding(16)
                        .background(.white, in: RoundedRectangle(cornerRadius: 21))
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("guide.place.\(place.id)")
                    .id(place.id)
                }
            }
            .scrollTargetLayout()
            .padding(.horizontal, 20)
        }
        // 恢复以行首为基准。详情覆盖列表时，隐藏列表的布局变化不得改写原浏览位置。
        .scrollTargetBehavior(.viewAligned)
        .scrollPosition(id: Binding(
            get: { visit.anchor },
            set: { id in
                if let id, visit.selected == nil, id != visit.anchor { visit.anchor = id }
            }
        ), anchor: .top)
        .id(visit.order)
        .accessibilityIdentifier("guide.list")
    }
}

/// 出行贴士只附着在已就绪的详情页。即使是冷启动，也先构建导航层级，再由当前详情呈现弹层。
private struct GuideDetail: View {
    let place: GuidePlace
    @Binding var visit: GuideVisit
    @State private var appeared = false

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Button {
                    visit.selected = nil
                } label: {
                    Label("旅行指南", systemImage: "chevron.left").font(.headline)
                        .frame(minHeight: 44)
                }
                .accessibilityIdentifier("guide.back.\(place.id)")
                Spacer()
                Text("HANGZHOU").font(.caption.weight(.bold)).tracking(2).foregroundStyle(Color.fog)
            }
            .padding(.vertical, 10)
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    ZStack(alignment: .bottomLeading) {
                        LakeScene()
                        LinearGradient(colors: [.clear, Color.ink.opacity(0.85)], startPoint: .top, endPoint: .bottom)
                        VStack(alignment: .leading, spacing: 7) {
                            Label(place.walk, systemImage: place.symbol).font(.subheadline.weight(.medium))
                            Text(place.name).font(.system(size: 36, weight: .bold, design: .serif))
                                .accessibilityIdentifier("guide.title.\(place.id)")
                        }
                        .foregroundStyle(.white).padding(24)
                    }
                    .frame(height: 222).clipShape(RoundedRectangle(cornerRadius: 26))
                    // 仅为各地点共用的手记标题设置蓝色，正文继续继承指南的默认文字颜色。
                    Text("漫步手记")
                        .font(.title2.bold())
                        .foregroundStyle(Color(rgb: 0x0066CC))
                    Text(place.tip).font(.body).lineSpacing(8).fixedSize(horizontal: false, vertical: true)
                    Button {
                        visit.panel = .tips
                    } label: {
                        HStack {
                            Image(systemName: "map.fill")
                            Text("出行贴士")
                            Spacer()
                            Image(systemName: "chevron.up")
                        }
                        .font(.headline).foregroundStyle(Color.pine)
                        .padding(.horizontal, 20).frame(minHeight: 64)
                        .background(.white, in: RoundedRectangle(cornerRadius: 18))
                    }
                    .accessibilityIdentifier("guide.tips.\(place.id)")
                }
                .padding(.bottom, 24)
            }
        }
        .padding(.horizontal, 20)
        .background(Color.paper.ignoresSafeArea())
        .onAppear { appeared = true }
        .sheet(isPresented: Binding(
            get: { appeared && visit.panel != nil && visit.selected?.id == place.id },
            set: { visible in if !visible { visit.panel = nil } }
        )) {
            GuideNotes(place: place, panel: $visit.panel)
        }
    }
}

private struct GuideNotes: View {
    let place: GuidePlace
    @Binding var panel: GuideVisit.Panel?

    var body: some View {
        VStack(alignment: .leading, spacing: 15) {
            HStack {
                Label(place.name, systemImage: place.symbol).font(.headline).foregroundStyle(Color.pine)
                Spacer()
                Button { panel = nil } label: {
                    Image(systemName: "xmark").font(.subheadline.bold()).frame(width: 44, height: 44)
                        .background(.white, in: Circle())
                }
                .accessibilityLabel("关闭")
                .accessibilityIdentifier("guide.close.\(place.id)")
            }
            Text(panel == .nearby ? "周边漫步" : "出行贴士")
                .font(.system(size: 28, weight: .bold, design: .serif))
            ScrollView {
                Text(panel == .nearby ? place.nearby : "建议预留一小时，穿轻便的鞋。到达\(place.name)后，沿途留意步道标识，给想停下来的风景多留一点时间。")
                    .font(.body).lineSpacing(6).frame(maxWidth: .infinity, alignment: .leading)
            }
            if panel == .nearby {
                Button("返回贴士") { panel = .tips }
                    .font(.headline).frame(maxWidth: .infinity, minHeight: 56)
                    .accessibilityIdentifier("guide.return.\(place.id)")
            } else {
                // 各地点共用“探索周边”入口，只在当前弹层展示该地点的周边漫步建议。
                Button {
                    panel = .nearby
                } label: {
                    Text("探索周边")
                        .font(.headline).foregroundStyle(.white)
                        .frame(maxWidth: .infinity, minHeight: 56)
                        // 仅为“探索周边”设置蓝色背景，保持白字对比度和指南其他控件的原有配色。
                        .background(Color(rgb: 0x0066CC), in: Capsule())
                }
                .accessibilityIdentifier("guide.nearby.\(place.id)")
            }
        }
        .padding(24).foregroundStyle(Color.ink)
        .presentationBackground(Color.paper)
        .presentationDetents([.medium])
        .presentationDragIndicator(.visible)
    }
}
