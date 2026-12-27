import SwiftUI

struct Storefront: View {
    let explore: () -> Void
    private let ink = Color(red: 0.04, green: 0.24, blue: 0.24)
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                HStack {
                    Image(systemName: "sun.max.fill").foregroundStyle(.orange)
                    Text("晴屿市集").font(.title2.bold())
                    Spacer()
                    Text("春日特辑").font(.caption).foregroundStyle(.secondary)
                }
                VStack(alignment: .leading, spacing: 14) {
                    Label("岛屿生活  /  01", systemImage: "water.waves")
                    // 首页精选区的主标题单独展示，副标题沿用下方的主题文案。
                    Text("今日精选").font(.system(size: 38, weight: .bold))
                    Text("微风、阳光，和一件喜欢的小物。").font(.subheadline)
                    HStack {
                        Spacer()
                        Image(systemName: "sailboat.fill").font(.system(size: 70)).foregroundStyle(.white.opacity(0.8))
                    }
                }.foregroundStyle(.white).frame(maxWidth: .infinity, alignment: .leading)
                    .padding(26).background(LinearGradient(colors: [ink, .teal], startPoint: .topLeading,
                                                          endPoint: .bottomTrailing), in: RoundedRectangle(cornerRadius: 28))
                Text("按心情逛逛").font(.title3.bold())
                HStack(spacing: 12) {
                    ForEach(["leaf.fill", "cup.and.saucer.fill", "house.fill"], id: \.self) { icon in
                        Button(action: explore) {
                            Image(systemName: icon).font(.title).frame(maxWidth: .infinity, minHeight: 84)
                                .background(Color.teal.opacity(0.1), in: RoundedRectangle(cornerRadius: 18))
                        }.tint(.teal)
                    }
                }
                Button(action: explore) {
                    Label("浏览全部商品", systemImage: "square.grid.2x2.fill")
                        .font(.headline).frame(maxWidth: .infinity, minHeight: 44)
                }.buttonStyle(.borderedProminent).tint(.teal).buttonBorderShape(.capsule)
            }.padding(24)
        }
    }
}

struct Basket: View {
    let product: [String: String]
    @State private var quantity = 1
    @State private var coupon = ""
    @State private var preview = false
    @FocusState private var active: Bool
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HStack(spacing: 18) {
                    Image(systemName: product["symbol"] ?? "bag").font(.largeTitle).foregroundStyle(.teal)
                        .frame(width: 78, height: 86).background(.teal.opacity(0.10), in: RoundedRectangle(cornerRadius: 16))
                    VStack(alignment: .leading) {
                        Text(product["name"] ?? "").font(.title3.bold())
                        Stepper("数量  \(quantity)", value: $quantity, in: 1...9)
                    }
                }
                Divider()
                Text("优惠码").font(.headline)
                TextField("试填优惠码", text: $coupon).textFieldStyle(.roundedBorder).focused($active)
                    .accessibilityIdentifier("basket.coupon.redact").submitLabel(.done)
                HStack {
                    Text("商品合计").font(.headline)
                    Spacer()
                    Text("¥\(((Int(product["cents"] ?? "") ?? 0) * quantity) / 100)").font(.title2.bold())
                }
                // “立即结算”仅收起键盘并展示订单预览，不发起付款。橙色只应用到此按钮。
                Button { active = false; preview = true } label: {
                    Text("立即结算").font(.headline).frame(maxWidth: .infinity, minHeight: 44)
                }.buttonStyle(.borderedProminent).tint(.orange).buttonBorderShape(.capsule)
                Text("体验订单仅供预览，不会付款。").font(.footnote).foregroundStyle(.secondary)
            }.padding(24)
        }.scrollDismissesKeyboard(.interactively)
        .alert("订单预览", isPresented: $preview) { Button("知道了", role: .cancel) {} }
            message: { Text("本地体验已完成，没有发起交易。") }
    }
}
