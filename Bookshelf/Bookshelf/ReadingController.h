#import <UIKit/UIKit.h>
NS_ASSUME_NONNULL_BEGIN
/// 阅读页仅接收不可变展示数据，不保存读者键入的内容。
@interface ReadingController : UIViewController
- (instancetype)initWithBook:(NSString *)book excerpt:(NSString *)excerpt;
@end
NS_ASSUME_NONNULL_END
