#import <UIKit/UIKit.h>

// 部分自定义页签只让当前页面成为 child。按已核准的固定公开接口读取所有已装配的导航根。
// 不使用 KVC、任意选择器或手势重放。签名不符、索引失效或正在切换时不做改变。
@protocol LLIndexedTabHost <NSObject>
@property(nonatomic, readonly) NSArray<UIViewController *> * _Nonnull viewControllers;
@property(nonatomic) NSUInteger selectedIndex;
@end

static inline NSArray<UIViewController *> * _Nullable LLTabChildren(UIViewController * _Nonnull host) {
    @try {
        id<LLIndexedTabHost> tabs = (id<LLIndexedTabHost>)host;
        if (![tabs respondsToSelector:@selector(viewControllers)] ||
            ![tabs respondsToSelector:@selector(selectedIndex)] ||
            ![tabs respondsToSelector:@selector(setSelectedIndex:)]) return nil;
        NSMethodSignature *getter = [host methodSignatureForSelector:@selector(selectedIndex)];
        NSMethodSignature *setter = [host methodSignatureForSelector:@selector(setSelectedIndex:)];
        NSMethodSignature *children = [host methodSignatureForSelector:@selector(viewControllers)];
        if (!getter || !setter || !children || setter.numberOfArguments != 3 ||
            children.methodReturnType[0] != '@' || strcmp(getter.methodReturnType, @encode(NSUInteger)) ||
            strcmp([setter getArgumentTypeAtIndex:2], @encode(NSUInteger))) return nil;
        NSArray *pages = tabs.viewControllers;
        if (![pages isKindOfClass:NSArray.class] || pages.count > 32 || tabs.selectedIndex >= pages.count) return nil;
        for (id page in pages) if (![page isKindOfClass:UIViewController.class]) return nil;
        return pages;
    } @catch (__unused NSException *exception) { return nil; }
}

static inline UIViewController * _Nullable LLTabCurrent(UIViewController * _Nonnull host) {
    @try {
        NSArray *pages = LLTabChildren(host);
        return pages ? pages[((id<LLIndexedTabHost>)host).selectedIndex] : nil;
    } @catch (__unused NSException *exception) { return nil; }
}

static inline BOOL LLTabSelect(UIViewController * _Nonnull host, UIViewController * _Nonnull target) {
    @try {
        NSArray *pages = LLTabChildren(host);
        if (!pages) return NO;
        NSUInteger index = [pages indexOfObjectIdenticalTo:target];
        if (index == NSNotFound) return NO;
        ((id<LLIndexedTabHost>)host).selectedIndex = index;
        return LLTabCurrent(host) == target;
    } @catch (__unused NSException *exception) { return NO; }
}

// 仅在有明确清单的 Debug 构建导入。调用者只能从包内已批准的路径取下一层。
// 调用 Objective-C 的默认 init，保留业务自己的初始化逻辑，拒绝框架类、容器和跨包类。
static inline UIViewController * _Nullable LLCreateBrowsePage(NSString * _Nonnull name) {
    @try {
        Class type = NSClassFromString(name);
        if (!type || ![type isSubclassOfClass:UIViewController.class] ||
            [type isSubclassOfClass:UINavigationController.class] ||
            [type isSubclassOfClass:UITabBarController.class] ||
            [NSBundle bundleForClass:type] != NSBundle.mainBundle) {
            return nil;
        }
        UIViewController *page = [[type alloc] init];
        return page.class == type && !page.parentViewController ? page : nil;
    } @catch (__unused NSException *exception) {
        return nil;
    }
}
