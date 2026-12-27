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

    var body: some View {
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
        .preferredColorScheme(.light)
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
            Spacer()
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
                Text("查看今日路线")
                Image(systemName: "arrow.right")
            }
            .font(.headline).foregroundStyle(.white)
            .frame(maxWidth: .infinity, minHeight: 56)
            .background(Color.pine, in: Capsule())
        }
        .accessibilityIdentifier("journey.route")
        .padding(.horizontal, 20).padding(.vertical, 12)
    }
}
