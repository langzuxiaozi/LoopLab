import SwiftUI

/// 三种水果都用同一个 100×100 画布绘制，尺寸变化时按比例缩放。
/// 插图没有网络及图片缓存依赖，重启之后商品背景和位置保持稳定。
enum Fruit: String, CaseIterable, Identifiable {
    case citrus, pear, blueberry

    var id: String { rawValue }

    var name: String {
        switch self {
        case .citrus: return "秭归红心脐橙"
        case .pear: return "库尔勒香梨"
        case .blueberry: return "云南高山蓝莓"
        }
    }

    var pack: String {
        switch self {
        case .citrus: return "湖北 · 4 枚装 / 约 1 kg"
        case .pear: return "新疆 · 6 枚装 / 约 900 g"
        case .blueberry: return "云南 · 特大果 / 125 g"
        }
    }

    /// 示例商品均按整元结算，不涉及浮点金额精度。
    var price: Int {
        switch self {
        case .citrus: return 26
        case .pear: return 22
        case .blueberry: return 38
        }
    }
}

struct FruitArtwork: View {
    let fruit: Fruit

    var body: some View {
        Canvas { context, size in
            let unit = min(size.width, size.height) / 100
            context.scaleBy(x: unit, y: unit)
            switch fruit {
            case .citrus: drawCitrus(in: &context)
            case .pear: drawPear(in: &context)
            case .blueberry: drawBerries(in: &context)
            }
        }
        .aspectRatio(1, contentMode: .fit)
        .background(backdrop, in: RoundedRectangle(cornerRadius: 19, style: .continuous))
        .accessibilityHidden(true)
    }

    private var backdrop: Color {
        switch fruit {
        case .citrus: return Color(red: 1, green: 0.92, blue: 0.81)
        case .pear: return Color(red: 0.93, green: 0.95, blue: 0.81)
        case .blueberry: return Color(red: 0.89, green: 0.91, blue: 0.98)
        }
    }

    /// 每颗果实都从左上受光，颜色由亮到暗，不依赖具体设备的显示比例。
    private func ball(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ colors: [Color], in c: inout GraphicsContext) {
        let shape = Path(ellipseIn: CGRect(x: x-r, y: y-r, width: r*2, height: r*2))
        let light = CGPoint(x: x-r*0.37, y: y-r*0.50)
        c.fill(shape, with: .radialGradient(Gradient(colors: colors), center: light, startRadius: 0, endRadius: r*1.55))
    }

    /// 叶片使用局部坐标，可在不同商品插画里旋转后复用。
    private func leaf(at origin: CGPoint, angle: Double, in c: GraphicsContext) {
        var layer = c
        layer.translateBy(x: origin.x, y: origin.y)
        layer.rotate(by: .degrees(angle))
        var outline = Path()
        outline.move(to: .zero)
        outline.addQuadCurve(to: CGPoint(x: 31, y: 0), control: CGPoint(x: 8, y: -15))
        outline.addQuadCurve(to: .zero, control: CGPoint(x: 20, y: 13))
        layer.fill(outline, with: .color(Color(red: 0.16, green: 0.41, blue: 0.21)))
        var vein = Path()
        vein.move(to: .zero)
        vein.addLine(to: CGPoint(x: 23, y: 0))
        layer.stroke(vein, with: .color(.white.opacity(0.35)), lineWidth: 1)
    }

    private func drawCitrus(in c: inout GraphicsContext) {
        ball(42, 49, 29, [.yellow, .orange, Color(red: 0.86, green: 0.24, blue: 0.04)], in: &c)
        leaf(at: CGPoint(x: 37, y: 25), angle: -17, in: c)
        let center = CGPoint(x: 62, y: 62)
        ball(62, 62, 26, [.yellow, .orange], in: &c)
        ball(62, 62, 24, [.white, Color(red: 1, green: 0.86, blue: 0.68)], in: &c)
        // 瓣之间保留浅色内皮，缩至小图时也能辨认轮廓。
        for i in 0..<10 {
            let angle = Double(i) * 36 + 6
            var slice = Path()
            slice.move(to: center)
            slice.addArc(center: center, radius: 21, startAngle: .degrees(angle),
                         endAngle: .degrees(angle+32), clockwise: false)
            slice.closeSubpath()
            c.fill(slice, with: .color(Color(red: 0.98, green: 0.30, blue: 0.13).opacity(i.isMultiple(of: 2) ? 1 : 0.84)))
        }
        ball(62, 62, 2, [.white], in: &c)
    }

    private func drawPear(in c: inout GraphicsContext) {
        var stem = Path()
        stem.move(to: CGPoint(x: 53, y: 31))
        stem.addQuadCurve(to: CGPoint(x: 61, y: 10), control: CGPoint(x: 52, y: 20))
        c.stroke(stem, with: .color(.brown), style: StrokeStyle(lineWidth: 3.5, lineCap: .round))
        leaf(at: CGPoint(x: 55, y: 21), angle: 193, in: c)

        var pear = Path()
        pear.move(to: CGPoint(x: 54, y: 25))
        pear.addCurve(to: CGPoint(x: 22, y: 65), control1: CGPoint(x: 36, y: 24), control2: CGPoint(x: 39, y: 46))
        pear.addCurve(to: CGPoint(x: 77, y: 62), control1: CGPoint(x: 11, y: 98), control2: CGPoint(x: 83, y: 98))
        pear.addCurve(to: CGPoint(x: 54, y: 25), control1: CGPoint(x: 74, y: 44), control2: CGPoint(x: 69, y: 24))
        let tones = Gradient(colors: [Color(red: 1, green: 0.96, blue: 0.43),
                                      Color(red: 0.75, green: 0.81, blue: 0.13),
                                      Color(red: 0.57, green: 0.58, blue: 0.07)])
        c.fill(pear, with: .radialGradient(tones, center: CGPoint(x: 39, y: 48), startRadius: 2, endRadius: 43))
        for pos in [(43,38), (51,33), (64,48), (58,54), (36,64), (47,71), (51,63), (62,69), (66,75)] {
            ball(CGFloat(pos.0), CGFloat(pos.1), 1, [.brown.opacity(0.42)], in: &c)
        }
    }

    private func drawBerries(in c: inout GraphicsContext) {
        leaf(at: CGPoint(x: 55, y: 34), angle: -40, in: c)
        leaf(at: CGPoint(x: 48, y: 32), angle: -130, in: c)
        let tones = [Color(red: 0.63, green: 0.72, blue: 0.96),
                     Color(red: 0.26, green: 0.29, blue: 0.55),
                     Color(red: 0.12, green: 0.12, blue: 0.26)]
        for (x, y) in [(47, 34), (28, 51), (70, 47), (64, 70), (39, 69), (51, 52)] {
            ball(CGFloat(x), CGFloat(y), 16, tones, in: &c)
            var star = Path()
            for index in 0..<10 {
                let r = index.isMultiple(of: 2) ? 7.0 : 3.0
                let a = Double(index) * .pi / 5
                let p = CGPoint(x: Double(x) + r * cos(a) + 2, y: Double(y) + r * sin(a) - 5)
                if index == 0 { star.move(to: p) } else { star.addLine(to: p) }
            }
            c.fill(star, with: .color(tones[2]))
        }
    }
}
