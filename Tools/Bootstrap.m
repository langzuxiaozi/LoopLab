#import <UIKit/UIKit.h>

// 此文件仅参与工具发起的 Debug 链接。业务 Target 不需要 import 或生命周期回调。
// 注册完成通知后再进入主队列，避免启动期间过早创建窗口，或把启动通知传给 Swift。
extern void LoopLabStart(void);
__attribute__((constructor)) static void LLRegister(void) {
    @autoreleasepool {
        [[NSNotificationCenter defaultCenter]
            addObserverForName:UIApplicationDidFinishLaunchingNotification
                        object:nil queue:[NSOperationQueue mainQueue]
                    usingBlock:^(__unused NSNotification *event) {
            dispatch_async(dispatch_get_main_queue(), ^{ LoopLabStart(); });
        }];
    }
}
