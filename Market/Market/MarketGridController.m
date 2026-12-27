#import "ShopControllers.h"
#import <TidePrice/TidePrice.h>

@interface MarketTile : UICollectionViewCell
@property (nonatomic, strong) UILabel *nameLabel;
@property (nonatomic, strong) UILabel *priceLabel;
@property (nonatomic, strong) UIImageView *art;
@end

@implementation MarketTile
- (instancetype)initWithFrame:(CGRect)frame {
    if ((self = [super initWithFrame:frame])) {
        self.contentView.backgroundColor = UIColor.secondarySystemGroupedBackgroundColor;
        self.contentView.layer.cornerRadius = 20;
        _art = [UIImageView new];
        _art.contentMode = UIViewContentModeCenter;
        _art.layer.cornerRadius = 14;
        _art.tintColor = UIColor.systemTealColor;
        _nameLabel = [UILabel new];
        _nameLabel.font = [UIFont preferredFontForTextStyle:UIFontTextStyleHeadline];
        _priceLabel = [UILabel new];
        _priceLabel.textColor = UIColor.systemOrangeColor;
        _priceLabel.font = [UIFont preferredFontForTextStyle:UIFontTextStyleSubheadline];
        UIStackView *stack = [[UIStackView alloc] initWithArrangedSubviews:@[_art, _nameLabel, _priceLabel]];
        stack.axis = UILayoutConstraintAxisVertical;
        stack.spacing = 8;
        stack.translatesAutoresizingMaskIntoConstraints = NO;
        [self.contentView addSubview:stack];
        [NSLayoutConstraint activateConstraints:@[
            [stack.topAnchor constraintEqualToAnchor:self.contentView.topAnchor constant:12],
            [stack.leadingAnchor constraintEqualToAnchor:self.contentView.leadingAnchor constant:12],
            [stack.trailingAnchor constraintEqualToAnchor:self.contentView.trailingAnchor constant:-12],
            [stack.bottomAnchor constraintEqualToAnchor:self.contentView.bottomAnchor constant:-12]
        ]];
        [_art setContentHuggingPriority:UILayoutPriorityDefaultLow - 1 forAxis:UILayoutConstraintAxisVertical];
    }
    return self;
}
- (void)display:(MarketProduct)product {
    UILabel *name = self.nameLabel;
    NSString *sku = product[@"sku"];
    name.accessibilityIdentifier = [@"catalog.name." stringByAppendingString:sku];
    name.text = product[@"name"];
    // 仅海盐香氛的名称使用蓝色。复用到其他商品时恢复系统文字色，避免沿用上一件商品的颜色。
    name.textColor = [sku isEqualToString:@"mist"] ? UIColor.systemBlueColor : UIColor.labelColor;
    self.priceLabel.text = TidePriceString([product[@"cents"] integerValue]);
    self.art.backgroundColor = [UIColor.systemTealColor colorWithAlphaComponent:0.10];
    self.art.image = [UIImage systemImageNamed:product[@"symbol"]
                            withConfiguration:[UIImageSymbolConfiguration configurationWithPointSize:40]];
}
@end

@interface MarketGridController ()
@property (nonatomic, copy) NSArray<MarketProduct> *items;
@property (nonatomic, copy) void (^openProduct)(NSString *);
@end

@implementation MarketGridController
- (instancetype)initWithItems:(NSArray<MarketProduct> *)items open:(void (^)(NSString *))open {
    UICollectionViewFlowLayout *layout = [UICollectionViewFlowLayout new];
    layout.sectionInset = UIEdgeInsetsMake(14, 18, 30, 18);
    layout.minimumInteritemSpacing = 12;
    layout.minimumLineSpacing = 14;
    if ((self = [super initWithCollectionViewLayout:layout])) {
        _items = [items copy];
        _openProduct = [open copy];
        self.title = @"全部好物";
    }
    return self;
}
- (void)viewDidLoad {
    [super viewDidLoad];
    self.collectionView.backgroundColor = UIColor.systemGroupedBackgroundColor;
    [self.collectionView registerClass:MarketTile.class forCellWithReuseIdentifier:@"tile"];
}
- (void)viewDidLayoutSubviews {
    [super viewDidLayoutSubviews];
    UICollectionViewFlowLayout *layout = (UICollectionViewFlowLayout *)self.collectionView.collectionViewLayout;
    CGFloat width = MAX(1, floor((self.collectionView.bounds.size.width - 48) / 2));
    if (width != layout.itemSize.width) { layout.itemSize = CGSizeMake(width, 206); }
}
- (NSInteger)collectionView:(UICollectionView *)collectionView numberOfItemsInSection:(NSInteger)section {
    return self.items.count;
}
- (__kindof UICollectionViewCell *)collectionView:(UICollectionView *)view cellForItemAtIndexPath:(NSIndexPath *)path {
    MarketTile *tile = [view dequeueReusableCellWithReuseIdentifier:@"tile" forIndexPath:path];
    [tile display:self.items[path.item]];
    return tile;
}
- (void)collectionView:(UICollectionView *)collectionView didSelectItemAtIndexPath:(NSIndexPath *)path {
    if (path.item < self.items.count) { self.openProduct(self.items[path.item][@"sku"]); }
}
@end
