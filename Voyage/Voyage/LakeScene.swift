import SwiftUI

/// 以 400 × 212 的设计坐标绘制湖光山色。仅在尺寸变化时按比例缩放，
/// 没有随机采样、网络加载或持续动画，重新打开同一行程时风景保持一致。
struct LakeScene: View {
    var body: some View {
        Canvas { context, size in
            guard size.width > 0, size.height > 0 else { return }
            context.scaleBy(x: size.width / 400, y: size.height / 212)
            Self.drawSky(in: &context)
            Self.drawHills(in: &context)
            Self.drawPagoda(in: &context)
            Self.drawWater(in: &context)
        }
        .accessibilityHidden(true)
    }

    private static func drawSky(in context: inout GraphicsContext) {
        let sky = Gradient(colors: [Color(rgb: 0x9CCAD1), Color(rgb: 0xFDE2BB)])
        context.fill(Path(CGRect(x: 0, y: 0, width: 400, height: 165)),
                     with: .linearGradient(sky, startPoint: .zero, endPoint: CGPoint(x: 0, y: 140)))
        context.fill(Path(ellipseIn: CGRect(x: 218, y: 25, width: 63, height: 63)),
                     with: .color(Color(rgb: 0xFFF0C8)))
        // 两侧略微抬起的短弧组成远处的飞鸟。
        for (x, y) in [(182, 49), (203, 39), (184, 32), (142, 77)] {
            let a = CGFloat(x), b = CGFloat(y)
            var bird = Path()
            bird.move(to: CGPoint(x: a - 6, y: b))
            bird.addQuadCurve(to: CGPoint(x: a, y: b + 3), control: CGPoint(x: a - 2, y: b))
            bird.addQuadCurve(to: CGPoint(x: a + 6, y: b), control: CGPoint(x: a + 2, y: b))
            context.stroke(bird, with: .color(Color(rgb: 0x2F6667)), lineWidth: 1.15)
        }
    }

    /// 三层轮廓叠放，远山雾蓝，近山墨绿。每层共用一条完整的闭合填充路径。
    private static func drawHills(in context: inout GraphicsContext) {
        let bands: [(UInt32, [CGFloat])] = [
            (0x8FB3AC, [62, 75, 56, 69, 88, 85, 77, 85, 66, 83, 88, 63, 69, 55, 66, 70, 85, 76, 67, 48, 43]),
            (0x508887, [82, 77, 92, 89, 84, 75, 91, 96, 109, 103, 98, 94, 105, 99, 87, 83, 96, 79, 86, 75, 64]),
            (0x205F60, [88, 82, 92, 79, 92, 90, 101, 111, 117, 112, 117, 125, 122, 118, 106, 98, 93, 97, 92, 84, 78])
        ]
        for (color, heights) in bands {
            var hill = Path()
            hill.move(to: CGPoint(x: 0, y: 145))
            for (i, y) in heights.enumerated() {
                hill.addLine(to: CGPoint(x: CGFloat(i) * 20, y: y))
            }
            hill.addLine(to: CGPoint(x: 400, y: 145))
            hill.closeSubpath()
            context.fill(hill, with: .color(Color(rgb: color)))
        }
        for i in 0..<60 {
            let x = CGFloat(250 + i * 3)
            let y = 131 - (x - 250) * 0.19 - CGFloat((i * 11) % 9)
            let tree = Path(ellipseIn: CGRect(x: x, y: y, width: 19, height: 38))
            context.fill(tree, with: .color(Color(rgb: 0x134D4C)))
        }
    }

    private static func drawPagoda(in context: inout GraphicsContext) {
        let ink = GraphicsContext.Shading.color(Color(rgb: 0x173F40))
        context.fill(Path(CGRect(x: 317, y: 24, width: 2, height: 23)), with: ink)
        // 塔身逐层收分，檐角两端向上出挑。
        for level in 0..<5 {
            let y = CGFloat(44 + level * 12), r = CGFloat(13 + level * 2)
            context.fill(Path(CGRect(x: 324 - r, y: y, width: 2 * r - 12, height: 12)), with: ink)
            var roof = Path()
            roof.move(to: CGPoint(x: 318 - r, y: y - 3))
            roof.addQuadCurve(to: CGPoint(x: 318, y: y - 10), control: CGPoint(x: 313, y: y - 3))
            roof.addQuadCurve(to: CGPoint(x: 318 + r, y: y - 3), control: CGPoint(x: 323, y: y - 3))
            roof.addLine(to: CGPoint(x: 318 + r - 5, y: y))
            roof.addLine(to: CGPoint(x: 318 - r + 5, y: y))
            roof.closeSubpath()
            context.fill(roof, with: ink)
            for dx in [-3, 2] {
                context.fill(Path(CGRect(x: CGFloat(318 + dx), y: y + 1, width: 2, height: 4)),
                             with: .color(Color(rgb: 0xE9A875)))
            }
        }
    }

    private static func drawWater(in context: inout GraphicsContext) {
        let water = Gradient(colors: [Color(rgb: 0x84C5BA), Color(rgb: 0x206867)])
        context.fill(Path(CGRect(x: 0, y: 139, width: 400, height: 73)),
                     with: .linearGradient(water, startPoint: CGPoint(x: 0, y: 139), endPoint: CGPoint(x: 0, y: 212)))
        // 使用固定序列给倒影安排错落的长度，左右留白给标题与小船。
        for i in 0..<70 {
            let x = CGFloat((i * 113) % 400), y = CGFloat(140 + (i * 23) % 72)
            let glint = CGRect(x: x, y: y, width: CGFloat(7 + (i * 17) % 31), height: 1)
            context.fill(Path(glint), with: .color(.white.opacity(0.24)))
        }
        var sail = Path()
        sail.move(to: CGPoint(x: 263, y: 114))
        sail.addQuadCurve(to: CGPoint(x: 239, y: 165), control: CGPoint(x: 259, y: 149))
        sail.addLine(to: CGPoint(x: 263, y: 161))
        sail.closeSubpath()
        context.fill(sail, with: .color(Color(rgb: 0xFFE7C0)))
        var jib = Path()
        jib.move(to: CGPoint(x: 266, y: 121))
        jib.addLine(to: CGPoint(x: 284, y: 164))
        jib.addLine(to: CGPoint(x: 266, y: 161))
        jib.closeSubpath()
        context.fill(jib, with: .color(Color(rgb: 0xE27A4E)))
        var boat = Path()
        boat.move(to: CGPoint(x: 235, y: 167))
        boat.addLine(to: CGPoint(x: 291, y: 167))
        boat.addLine(to: CGPoint(x: 284, y: 173))
        boat.addLine(to: CGPoint(x: 242, y: 173))
        boat.closeSubpath()
        context.fill(boat, with: .color(Color(rgb: 0x143D3F)))
    }
}
