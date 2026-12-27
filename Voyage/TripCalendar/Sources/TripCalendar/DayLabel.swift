import Foundation

/// 起点采用目的地的日历日。按天计算可跨月，不使用固定的秒数增量。
public enum DayLabel {
    public static func title(for day: Int) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Shanghai") ?? .current
        guard let origin = calendar.date(from: DateComponents(year: 2027, month: 5, day: 16)),
              (1...365).contains(day),
              let date = calendar.date(byAdding: .day, value: day - 1, to: origin) else { return "待定" }
        return "\(calendar.component(.month, from: date))月\(calendar.component(.day, from: date))日"
    }
}
