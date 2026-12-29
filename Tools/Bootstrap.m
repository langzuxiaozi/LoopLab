#import <UIKit/UIKit.h>

// 此文件仅参与工具发起的 Debug 链接。业务 Target 不需要 import 或生命周期回调。
// 注册完成通知后再进入主队列，避免启动期间过早创建窗口，或把启动通知传给 Swift。
// extern 留给链接器解析。Host.swift 用 @_cdecl 导出同名 C 符号，
// 所以这里能直接调用 Swift 入口，无须依赖宿主的桥接头或 AppDelegate 类型。
extern void LoopLabStart(void);
__attribute__((constructor)) static void LLRegister(void) {
    // 镜像初始化时应用的事件循环可能尚未启动，给注册过程产生的临时对象单独设释放池。
    @autoreleasepool {
        [[NSNotificationCenter defaultCenter]
            addObserverForName:UIApplicationDidFinishLaunchingNotification
                        object:nil queue:[NSOperationQueue mainQueue]
                    usingBlock:^(__unused NSNotification *event) {
            // 即使通知已经在主线程派发，异步提交仍有意义。让当前通知回调先返回，
            // 再检查已连接的 Scene，后续激活的 Scene 由 LoopCoordinator 接手。
            dispatch_async(dispatch_get_main_queue(), ^{ LoopLabStart(); });
        }];
    }
}
