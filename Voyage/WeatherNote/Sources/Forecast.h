#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// 与界面分离的离线示例天气。用只读属性保证温度和图标始终来自同一份预报。
@interface Forecast : NSObject
@property (nonatomic, readonly) NSInteger temperature;
@property (nonatomic, copy, readonly) NSString *symbol;
- (instancetype)initWithDay:(NSInteger)day NS_DESIGNATED_INITIALIZER;
- (instancetype)init NS_UNAVAILABLE;
@end

NS_ASSUME_NONNULL_END
