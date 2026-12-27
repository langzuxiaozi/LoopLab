import SwiftUI

@main
struct CartApp: App {
    var body: some Scene {
        WindowGroup { Storefront() }
    }
}

/// 示例的状态全部留在本次会话中，关闭重开后回到同一份购物车。
/// 数量只允许 0…9，零数量表示商品不在购物车中，避免用两套数据描述商品是否已移除。
private struct Storefront: View {
    enum Tab: String, CaseIterable {
        case home = "逛逛", cart = "购物车", orders = "订单"

        var icon: String {
            switch self {
            case .home: return "house"
            case .cart: return "basket"
            case .orders: return "shippingbox"
            }
        }
    }

    @State private var tab = Tab.cart
    @State private var units = Dictionary(uniqueKeysWithValues: Fruit.allCases.map { ($0, 1) })
    @State private var editing = false
    @State private var confirms = false
    @State private var orders: [String] = []
    @Environment(\.colorScheme) private var scheme

    private let green = Color(red: 0.08, green: 0.36, blue: 0.26)
    private var accent: Color { scheme == .dark ? .mint : green }
    private var paper: Color { scheme == .dark ? Color(.secondarySystemBackground) : .white }
    private var background: Color { scheme == .dark ? .black : Color(red: 0.965, green: 0.973, blue: 0.954) }
    private var count: Int { units.values.reduce(0, +) }
    private var subtotal: Int { Fruit.allCases.reduce(0) { $0 + $1.price * units[$1, default: 0] } }
    private var shipping: Int { subtotal == 0 || subtotal >= 60 ? 0 : 6 }
    private var discount: Int { subtotal >= 80 ? 8 : 0 }
    private var total: Int { subtotal + shipping - discount }

    var body: some View {
        VStack(spacing: 0) {
            header
            ScrollView {
                VStack(spacing: 16) {
                    switch tab {
                    case .cart where count > 0:
                        delivery
                        products
                        summary
                    case .cart:
                        empty("购物车是空的", symbol: "basket")
                    case .home:
                        products
                    case .orders where orders.isEmpty:
                        empty("还没有订单", symbol: "shippingbox")
                    case .orders:
                        ForEach(orders.indices.reversed(), id: \.self) { index in
                            Label(orders[index], systemImage: "bag.badge.plus")
                                .padding().frame(maxWidth: .infinity, alignment: .leading)
                                .background(paper, in: RoundedRectangle(cornerRadius: 16))
                        }
                    }
                }
                .padding(.horizontal, 18)
                .padding(.bottom, 16)
            }
            if tab == .cart, count > 0 { checkout }
            // 底栏参与纵向布局，按实际高度占位，避免覆盖结算按钮和列表末尾。
            tabs
        }
        .background(background)
        .tint(accent)
        .sheet(isPresented: $confirms) { confirmation }
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 10) {
            Text(tab.rawValue).font(.largeTitle.bold())
                .accessibilityIdentifier("cart.title")
            if tab == .cart, count > 0 {
                Text("\(count)").font(.subheadline.bold().monospacedDigit())
                    .padding(.horizontal, 9).padding(.vertical, 4)
                    .foregroundStyle(accent)
                    .background(accent.opacity(0.11), in: Capsule())
            }
            Spacer()
            if tab == .cart, count > 0 {
                Button(editing ? "完成" : "编辑") { editing.toggle() }
                    .font(.body.weight(.medium))
                    .frame(minWidth: 44, minHeight: 44)
                    .accessibilityIdentifier("cart.edit")
            }
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 14)
    }

    private var delivery: some View {
        HStack(spacing: 10) {
            Image(systemName: "truck.box.fill").font(.title3)
            Text("今日配送").bold()
            Spacer()
            Text(shipping == 0 ? "已免运费" : "满 ¥60 免运费").font(.subheadline)
        }
        .padding(.horizontal, 17).padding(.vertical, 12)
        .foregroundStyle(.white)
        .background(green, in: RoundedRectangle(cornerRadius: 15))
    }

    /// 始终按目录顺序渲染，避免字典随机遍历顺序引发图片与位置错配。
    private var products: some View {
        let visible = Fruit.allCases.filter { tab == .home || units[$0, default: 0] > 0 }
        return VStack(spacing: 0) {
            ForEach(visible) { fruit in
                if visible.first != fruit { Divider() }
                HStack(spacing: 14) {
                    FruitArtwork(fruit: fruit).frame(width: 86, height: 86)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(fruit.name).font(.headline)
                            .accessibilityIdentifier("cart.product.\(fruit.id)")
                        Text(fruit.pack).font(.caption).foregroundStyle(.secondary)
                        HStack(spacing: 3) {
                            Text("¥\(fruit.price)").font(.system(.title3, design: .rounded).weight(.bold))
                            Spacer(minLength: 0)
                            if editing && tab == .cart {
                                Button("移除", role: .destructive) {
                                    units[fruit] = 0
                                    if count == 0 { editing = false }
                                }
                                .font(.subheadline).frame(minHeight: 36)
                            } else {
                                quantity(fruit)
                            }
                        }
                        .padding(.top, 3)
                    }
                }
                .padding(.vertical, 13)
            }
        }
        .padding(.horizontal, 15)
        .background(paper, in: RoundedRectangle(cornerRadius: 23, style: .continuous))
    }

    /// VoiceOver 的按钮名称带商品名，让相邻的多个加减按钮在朗读时也能区分。
    private func quantity(_ fruit: Fruit) -> some View {
        let n = units[fruit, default: 0]
        let minimum = tab == .cart ? 1 : 0
        return HStack(spacing: 0) {
            Button {
                units[fruit] = max(minimum, n - 1)
            } label: {
                Image(systemName: "minus").frame(width: 35, height: 36)
            }
            .disabled(n <= minimum)
            .accessibilityLabel("减少\(fruit.name)")
            .accessibilityIdentifier("cart.remove.\(fruit.id)")
            Text("\(n)").font(.callout.weight(.semibold).monospacedDigit()).frame(minWidth: 23)
                .accessibilityIdentifier("cart.count.\(fruit.id)")
            Button {
                units[fruit] = min(9, n + 1)
            } label: {
                Image(systemName: "plus").frame(width: 35, height: 36)
            }
            .disabled(n >= 9)
            .accessibilityLabel("增加\(fruit.name)")
            .accessibilityIdentifier("cart.add.\(fruit.id)")
        }
        .font(.subheadline.weight(.semibold))
        .background(accent.opacity(0.075), in: Capsule())
    }

    private var summary: some View {
        VStack(spacing: 12) {
            LabeledContent("商品小计", value: "¥\(subtotal)")
            LabeledContent("配送费", value: shipping == 0 ? "免运费" : "¥\(shipping)")
            if discount > 0 {
                HStack {
                    Label("满 80 减 8", systemImage: "ticket")
                    Spacer()
                    Text("− ¥\(discount)").fontWeight(.semibold)
                }
                .foregroundStyle(accent)
            }
        }
        .font(.subheadline)
        .padding(18)
        .background(paper, in: RoundedRectangle(cornerRadius: 20))
    }

    private var checkout: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text("合计").font(.caption).foregroundStyle(.secondary)
                Text("¥\(total)").font(.system(.title, design: .rounded).bold())
                    .accessibilityIdentifier("cart.total")
            }
            Spacer()
            Button { confirms = true } label: {
                HStack(spacing: 8) {
                    // 购物车主操作沿用既有确认订单流程，文案只影响当前按钮。
                    Text("立即结算")
                    Image(systemName: "arrow.right")
                }
                .font(.headline)
                .padding(.horizontal, 26)
                .frame(minWidth: 178, minHeight: 54)
                .foregroundStyle(.white)
                // 仅为结算主按钮使用深红背景，保证白字清晰，不改变全局绿色主题。
                .background(Color(red: 0.80, green: 0.12, blue: 0.17), in: Capsule())
            }
            .accessibilityIdentifier("cart.checkout")
        }
        .padding(.horizontal, 24)
        .padding(.vertical, 14)
        .background(paper)
    }

    private var tabs: some View {
        HStack(spacing: 0) {
            ForEach(Tab.allCases, id: \.self) { destination in
                Button {
                    tab = destination
                    editing = false
                } label: {
                    VStack(spacing: 4) {
                        Image(systemName: destination.icon)
                            .symbolVariant(tab == destination ? .fill : .none)
                            .font(.title3)
                        Text(destination.rawValue).font(.caption2.weight(.medium))
                    }
                    .frame(maxWidth: .infinity, minHeight: 58)
                    .contentShape(Rectangle())
                }
                .foregroundStyle(tab == destination ? accent : .secondary)
                .accessibilityAddTraits(tab == destination ? .isSelected : [])
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("cart.tabs")
        .background(paper.ignoresSafeArea(edges: .bottom))
        .overlay(alignment: .top) { Divider() }
    }

    private func empty(_ message: String, symbol: String) -> some View {
        VStack(spacing: 20) {
            ContentUnavailableView(message, systemImage: symbol)
            Button("去逛逛") { tab = .home }.buttonStyle(.bordered)
        }
        .padding(.top, 90)
    }

    /// 仅在设备内生成示例订单，不发起支付或联网请求。
    private var confirmation: some View {
        VStack(spacing: 20) {
            Text("确认订单").font(.title2.bold())
            Text("共 \(count) 件 · 合计 ¥\(total)").font(.headline)
            Text("此为演示订单，不会实际扣款。").font(.subheadline).foregroundStyle(.secondary)
            Button("提交示例订单") {
                orders.append("订单 \(orders.count + 1) · \(count) 件 · ¥\(total)")
                units.removeAll()
                tab = .orders
                editing = false
                confirms = false
            }
            .buttonStyle(.borderedProminent).tint(green)
            .accessibilityIdentifier("cart.confirm")
            Button("返回购物车") { confirms = false }
        }
        .presentationDetents([.medium, .large])
    }
}
