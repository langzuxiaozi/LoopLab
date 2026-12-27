#import "ShopControllers.h"
#import "Delivery.h"
#import <TidePrice/TidePrice.h>

@interface ProductController ()
@property (nonatomic, copy) MarketProduct product;
@property (nonatomic, copy) void (^cartAction)(void);
@end
@implementation ProductController
- (instancetype)initWithProduct:(MarketProduct)product cart:(void (^)(void))cart {
    if ((self = [super initWithNibName:nil bundle:nil])) {
        _product = [product copy];
        _sku = [product[@"sku"] copy];
        _cartAction = [cart copy];
        self.title = @"商品详情";
    }
    return self;
}
- (void)viewDidLoad {
    [super viewDidLoad];
    self.view.backgroundColor = UIColor.systemBackgroundColor;
    UIImageView *art = [[UIImageView alloc] initWithImage:[UIImage systemImageNamed:self.product[@"symbol"]
        withConfiguration:[UIImageSymbolConfiguration configurationWithPointSize:76]]];
    art.contentMode = UIViewContentModeCenter;
    art.tintColor = UIColor.systemTealColor;
    art.backgroundColor = [UIColor.systemTealColor colorWithAlphaComponent:0.12];
    art.layer.cornerRadius = 28;
    UILabel *title = [UILabel new];
    title.accessibilityIdentifier = @"detail.title";
    title.text = self.product[@"name"];
    title.font = [UIFont preferredFontForTextStyle:UIFontTextStyleLargeTitle];
    UILabel *price = [UILabel new];
    price.text = TidePriceString([self.product[@"cents"] integerValue]);
    price.textColor = UIColor.systemOrangeColor;
    price.font = [UIFont preferredFontForTextStyle:UIFontTextStyleTitle1];
    UILabel *shipping = [UILabel new];
    shipping.text = DeliveryNote();
    shipping.numberOfLines = 0;
    shipping.textColor = UIColor.secondaryLabelColor;
    // 按钮标题与 openCart 的行为一致：只打开本地模拟购物车，不执行购买或写入账户。
    UIButtonConfiguration *style = [UIButtonConfiguration filledButtonConfiguration];
    style.title = @"打开购物车";
    style.cornerStyle = UIButtonConfigurationCornerStyleCapsule;
    // 仅为购物车按钮指定系统蓝色，商品图仍使用青色，按下时的颜色变化由 UIKit 处理。
    style.baseBackgroundColor = UIColor.systemBlueColor;
    UIButton *cart = [UIButton buttonWithConfiguration:style primaryAction:nil];
    cart.accessibilityIdentifier = @"detail.cart";
    [cart addTarget:self action:@selector(openCart) forControlEvents:UIControlEventTouchUpInside];
    UIStackView *stack = [[UIStackView alloc] initWithArrangedSubviews:@[art, title, price, shipping, cart]];
    stack.axis = UILayoutConstraintAxisVertical;
    stack.spacing = 20;
    stack.translatesAutoresizingMaskIntoConstraints = NO;
    [self.view addSubview:stack];
    [NSLayoutConstraint activateConstraints:@[
        [stack.topAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.topAnchor constant:18],
        [stack.leadingAnchor constraintEqualToAnchor:self.view.leadingAnchor constant:24],
        [stack.trailingAnchor constraintEqualToAnchor:self.view.trailingAnchor constant:-24],
        [art.heightAnchor constraintEqualToAnchor:self.view.heightAnchor multiplier:0.27],
        [cart.heightAnchor constraintEqualToConstant:54]
    ]];
}
- (void)openCart { self.cartAction(); }
@end
