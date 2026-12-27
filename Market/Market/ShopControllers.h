#import <UIKit/UIKit.h>
NS_ASSUME_NONNULL_BEGIN
typedef NSDictionary<NSString *, NSString *> *MarketProduct;

@interface MarketGridController : UICollectionViewController
- (instancetype)initWithItems:(NSArray<MarketProduct> *)items open:(void (^)(NSString *))open;
@end

@interface ProductController : UIViewController
@property (nonatomic, readonly, copy) NSString *sku;
- (instancetype)initWithProduct:(MarketProduct)product cart:(void (^)(void))cart;
@end
NS_ASSUME_NONNULL_END
