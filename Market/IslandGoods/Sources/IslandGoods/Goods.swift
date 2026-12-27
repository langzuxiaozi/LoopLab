import Foundation
/// 离线数据源模拟商品接口。SKU 只用于导航和复用识别，不将行号作为商品身份。
public enum Goods {
    public static let catalog: [[String: String]] = {
        let rows = [("mist","海盐香氛","wind",6900), ("mug","雾蓝陶杯","cup.and.saucer.fill",8900),
                    ("bag","轻帆布包","bag.fill",12900), ("lamp","月光台灯","lamp.desk.fill",19900),
                    ("pillow","云朵靠枕","bed.double.fill",5900), ("clock","潮汐时钟","clock.fill",13900),
                    ("tea","白桃乌龙","leaf.fill",4900), ("chair","藤编木椅","chair.fill",32900)]
        return rows.map { ["sku": $0.0, "name": $0.1, "symbol": $0.2, "cents": String($0.3)] }
    }()
}
