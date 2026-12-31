#import "OCLabel.h"

// 只提供真实的业务创建语句。创建键和绑定调用必须来自 Clang 虚拟文件。
@interface LLPriceFactory : NSObject
+ (UILabel *)priceLabel;
@end

@implementation LLPriceFactory
+ (UILabel *)priceLabel {
    UILabel *price = [UILabel new];
    price.text = @"OC v1";
    return price;
}
@end

UILabel *LLMakeOCLabel(void) {
    return [LLPriceFactory priceLabel];
}
