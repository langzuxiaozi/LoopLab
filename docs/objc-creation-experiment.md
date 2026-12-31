# Objective-C 无业务 ID 创建定位（实验）

[八章源码教程](learn/README.md) · [第 5 章　UIKit 创建定位原理](learn/05-uikit.md) · [第 6 章　索引与复拍证明](learn/06-identity.md)

另见 [Swift/UIKit 无业务 ID 创建定位](swift-uikit-creation.md)。两种语言可独立开启。

本文档与代码是实验分支，不是正式版本。默认关闭 AST 注入，不改变日常构建的参数清单；启用后只处理显式列出的宿主 App .m 文件。

## 已实现

- 使用 libclang AST 确认独立的单变量局部 UIView 子类声明和直接成员变量赋值，仅接收直接的单行 `[Class new]` 和 `[[Class alloc] init]`。保留原声明和求值，宏展开在原作用域追加绑定。复杂表达式、多声明、宏、同方法内同名局部声明和不支持的构造方式保守跳过。
- 例如 Market 中的 `_nameLabel = [UILabel new];`。要求左侧 AST 指向真实实例变量，控件声明类型与构造类型一致，语句直接位于复合语句中。局部变量赋值、`self.nameLabel = ...`、宏展开及同方法内同名的多次候选创建都跳过。
- Clang VFS 替身文件长度、换行和其他源码偏移保持不变，原始源码 SHA256 不变。
- 不向 UIView 设置 accessibilityIdentifier。已有业务 ID 优先；否则通过关联对象存储安装内 site 和独立结构键（相对路径、OC 方法 USR、变量名）。
- Mac 对安装索引、新类型、标识及当前文件摘要逐项校验；重复实例以 ambiguous 返回。创建键只证明声明，跨安装复拍必须手动确认；没有业务实例身份时不宣称已找到唯一实例。
- 默认未提供清单时，不调用 libclang，也不要求安装 Python clang 包。

进入映射阶段后，构建缓存下的 `creation-coverage.json` 记录文件覆盖率和跳过原因。详见 [报告说明](swift-uikit-creation.md#查看-swift-和-oc-的覆盖率)。Swift 和 OC 共用首个创建绑定保护，复拍要求原安装和当前安装均有可核验的创建索引。大工程采用[版本 3 分片索引](build-index.md)，OC 和 Swift 使用相同的分片规则。OC 的 AST 依赖编译参数、宏和头文件，继续按本轮输入解析。

## 本地验证

基线为 `a42c8cefb72af642dde22d261945d4ef212df671`。原始 ZIP 为 17,849 字节，SHA-256 为 `b0669d1f335fb347fd92c18b257bd1760549a4fec945cf56411cc9254d4496a6`。在干净的实验分支通过 `git apply --check --whitespace=error` 后应用。

本次补充检查宏展开记录和方法内所有同名局部变量，限制可传给 libclang 的解析选项，并区分真实业务 ID 与创建角色。即使业务 ID 恰好符合内部键格式，也不应触发手动复拍限制。重复实例不能提交手动匹配证明。未启用时保留原来的宏头内容。

Linux、Python 3.12、libclang 19 下运行以下命令。

```sh
python -m unittest discover -s Tests -p test_objc_creation.py -v
python -m unittest Tests.test_instrument Tests.test_locations
python -m pip install --target /tmp/occlang clang==19.1.7
export PYTHONPATH=/tmp/occlang LOOPLAB_LIBCLANG=/usr/lib/x86_64-linux-gnu/libclang-19.so.1
python -m unittest discover -s Tests -v
for name in Market Bookshelf; do
    Tools/loop check-device-build --project "$PWD/$name/$name.xcworkspace" --scheme "$name" --target "$name" --source-root "$name"
done
```

在本地直接运行 unittest 时，未安装 Python clang 绑定会跳过相关测试。macOS 和 Linux 的[自动回归](ci.md)都会加载匹配的绑定和动态库，要求至少 14 项 OC AST 测试通过且该组没有跳过。Linux 上以 Swift 6.0.3 搭配 libclang 19 和 clang 19.1.7 绑定，以及 [CI 使用的 libclang 18.1.1](ci.md) 分别运行，均通过 330 项全量测试，其中含 14 项 OC 创建定位测试。Linux 使用 Swift Foundation 读取 Market 的真实工程文件，macOS 仍由系统 plutil 转换。VFS 和 imacros 测试使用真实 JSON 清单和 libclang，模拟宿主源码选择，检查实际 AST 中的绑定调用。ARC/MRC 验证使用最小 Objective-C 类型声明。

`objc_root_class` 是声明根类的属性。libclang 18 能返回它的节点编号 431，但部分 Python 绑定无法将编号转换成枚举。[节点读取函数](../Tools/objc_creation.py)仅在此特定属性解码失败时允许继续。其他未知节点会停止实验映射，防止漏掉同名声明。重复业务 ID 和创建锚点的复拍限制见[状态与排障](reliability.md)。

两次样例构建均在调用 xcodebuild 时停止。Linux 未验证 Xcode、Swift/UIKit 编译链接、签名、安装或真机行为。

在 Mac 上可运行[两次安装的模拟器检查](ci.md#在模拟器上验证两次安装)。脚本为 [OC 标签](../Tests/Fixtures/Creation/OCLabel.m)明确指定模拟器 SDK、目标架构、头文件和 ARC 参数，核对 `price` 的创建行列、覆盖安装后的新位置和逐条手动复拍证明。参数只适用于该样例，业务工程仍需按下节准备清单。

## Mac 接入方式（待实机验证）

实验入口由环境变量 `LOOPLAB_OBJC_AST_ARGUMENTS` 指向本机 JSON 文件。键是所选业务根目录下的 .m 相对路径，值是**针对当前目标真实翻译单元**的 libclang 解析参数数组（SDK、target、头文件、宏、ARC 等）；参数中不得包含编译器程序名、源文件路径、输出文件、插件、响应文件等。还可设置 `LOOPLAB_LIBCLANG` 指向与 Python bindings 匹配的 libclang.dylib。此清单需由本地实际 Xcode 编译参数整理，不能把示意参数直接用作生产工程。缺失文件条目保持旧定位方式，解析出错时停止实验构建。

例如对于独立无依赖的测试 .m，参数形状为：
```json
{
  "Example.m": ["-x", "objective-c", "-isysroot", "/absolute/SDK/path", "-target", "arm64-apple-ios17.0", "-fobjc-arc"]
}
```

传入真实参数后运行现有构建入口 `Tools/loop check-device-build`，先验证 Bookshelf/Market，再使用独立开发副本测试真机。必须验证：
1. 未赋 AX ID 的 UILabel 可圈选并获得创建位置；业务 AX ID、文案和布局不变。
2. 原始源码摘要一致，增量构建加入/删除注释后旧 site 不被当成精确位置，当前安装索引正确更新。
3. 同一声明对应多个可见实例时返回歧义，手动确认也不能绕过重复实例检查。唯一创建锚点跨安装复拍仍需手动确认。
4. 保留 PCH、dependency scanning、Build Settings、ARC/MRC 和其他 Target 的配置；真机安装前核对链接符号及签名。

## 后续

自动提取 Xcode 实际编译参数以及 Swift/UIKit 真机构建是下一道门槛，本分支不声称完成它们。属性 setter 溯源、跨实例业务 ID、factory/多行/属性声明/XIB 等尚未实现；待最小闭环真实验证后再扩展。
