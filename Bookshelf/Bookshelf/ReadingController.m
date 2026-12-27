#import "ReadingController.h"
#import <os/log.h>

@interface ReadingController () <UITextFieldDelegate>
@property (nonatomic, copy) NSString *excerpt;
@end

@implementation ReadingController
- (instancetype)initWithBook:(NSString *)book excerpt:(NSString *)excerpt {
    if ((self = [super initWithNibName:nil bundle:nil])) {
        self.title = book;
        _excerpt = [excerpt copy];
    }
    return self;
}

- (void)viewDidLoad {
    [super viewDidLoad];
    self.view.backgroundColor = UIColor.systemGroupedBackgroundColor;
    UIColor *ink = [UIColor colorWithRed:0.04 green:0.32 blue:0.37 alpha:1];
    UIScrollView *page = [UIScrollView new];
    page.keyboardDismissMode = UIScrollViewKeyboardDismissModeInteractive;
    page.translatesAutoresizingMaskIntoConstraints = NO;
    [self.view addSubview:page];

    // 正文和笔记使用独立的层级，动态字体放大后，整个页面仍可滚动。
    UILabel *chapter = [UILabel new];
    chapter.text = @"第一章   /   岸边";
    chapter.font = [UIFont preferredFontForTextStyle:UIFontTextStyleHeadline];
    chapter.textColor = UIColor.systemTealColor;
    UILabel *passage = [UILabel new];
    passage.numberOfLines = 0;
    passage.text = self.excerpt;
    passage.font = [UIFont preferredFontForTextStyle:UIFontTextStyleTitle2];
    UILabel *heading = [UILabel new];
    heading.accessibilityIdentifier = @"shelf.detail.heading";
    // 札记区标题独立于书名和输入框提示，控件标识保持稳定，便于定位。
    heading.text = @"读书札记";
    // 仅为札记标题设置系统蓝色，让 UIKit 随浅色和深色外观自动调整色值。
    heading.textColor = UIColor.systemBlueColor;
    heading.numberOfLines = 0;
    // 在系统一级标题的原有特征上加入粗体，保留动态字体的文本样式。
    UIFontDescriptor *titleDescriptor = [UIFontDescriptor preferredFontDescriptorWithTextStyle:UIFontTextStyleTitle1];
    UIFontDescriptor *boldDescriptor = [titleDescriptor fontDescriptorWithSymbolicTraits:
        (titleDescriptor.symbolicTraits | UIFontDescriptorTraitBold)];
    // 字号传 0 以沿用描述符的字号。若系统无法匹配粗体，则保留原一级标题。
    heading.font = [UIFont fontWithDescriptor:(boldDescriptor ? boldDescriptor : titleDescriptor) size:0];
    for (UILabel *label in @[chapter, passage, heading]) {
        label.adjustsFontForContentSizeCategory = YES;
    }
    UITextField *draft = [UITextField new];
    draft.borderStyle = UITextBorderStyleRoundedRect;
    draft.placeholder = @"试写一句感想（离开即清空）";
    draft.returnKeyType = UIReturnKeyDone;
    draft.delegate = self;
    draft.autocorrectionType = UITextAutocorrectionTypeNo;
    draft.accessibilityIdentifier = @"reading.draft.redact";
    UIButtonConfiguration *style = [UIButtonConfiguration filledButtonConfiguration];
    style.baseBackgroundColor = ink;
    style.title = @"返回书架";
    style.cornerStyle = UIButtonConfigurationCornerStyleCapsule;
    UIButton *back = [UIButton buttonWithConfiguration:style primaryAction:nil];
    [back addTarget:self action:@selector(closeBook) forControlEvents:UIControlEventTouchUpInside];
    UIStackView *content = [[UIStackView alloc] initWithArrangedSubviews:@[chapter, passage, heading, draft, back]];
    content.axis = UILayoutConstraintAxisVertical;
    content.spacing = 18;
    [content setCustomSpacing:42 afterView:passage];
    content.translatesAutoresizingMaskIntoConstraints = NO;
    [page addSubview:content];
    UILayoutGuide *area = page.contentLayoutGuide;
    [NSLayoutConstraint activateConstraints:@[
        [page.topAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.topAnchor],
        [page.bottomAnchor constraintEqualToAnchor:self.view.keyboardLayoutGuide.topAnchor],
        [page.leadingAnchor constraintEqualToAnchor:self.view.leadingAnchor],
        [page.trailingAnchor constraintEqualToAnchor:self.view.trailingAnchor],
        [content.widthAnchor constraintEqualToAnchor:page.frameLayoutGuide.widthAnchor constant:-48],
        [content.leadingAnchor constraintEqualToAnchor:area.leadingAnchor constant:24],
        [content.trailingAnchor constraintEqualToAnchor:area.trailingAnchor constant:-24],
        [content.topAnchor constraintEqualToAnchor:area.topAnchor constant:28],
        [content.bottomAnchor constraintEqualToAnchor:area.bottomAnchor constant:-28],
        [draft.heightAnchor constraintGreaterThanOrEqualToConstant:50],
        [back.heightAnchor constraintGreaterThanOrEqualToConstant:48]
    ]];
}

- (void)closeBook { [self.navigationController popViewControllerAnimated:YES]; }

- (BOOL)textFieldShouldReturn:(UITextField *)textField {
    [textField resignFirstResponder];
    return YES;
}

- (void)textFieldDidBeginEditing:(UITextField *)textField {
    // 固定事件名用于排查布局问题，日志永远不包含输入文字。
    os_log(os_log_create(NSBundle.mainBundle.bundleIdentifier.UTF8String, "reading"), "editor_focus");
}
@end
