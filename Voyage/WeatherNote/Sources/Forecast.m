#import "Forecast.h"

@implementation Forecast

- (instancetype)initWithDay:(NSInteger)day {
    self = [super init];
    if (self) {
        // 使用固定数据，不要求定位或在线服务；未定义的日期沿用第一天。
        switch (day) {
            case 2:
                _temperature = 21;
                _symbol = @"cloud.sun.fill";
                break;
            case 3:
                _temperature = 19;
                _symbol = @"cloud.drizzle.fill";
                break;
            default:
                _temperature = 23;
                _symbol = @"sun.max.fill";
                break;
        }
    }
    return self;
}

@end
