# 从一次提交读懂自动回归

打开 GitHub 的 **Actions → LoopLab regression**，按提交 SHA 找到对应运行。先看失败的是哪个系统，再展开第一个失败的步骤。两个系统并行执行，可以分别查看日志。

[工作流定义](../.github/workflows/regression.yml)只在推送到 `experiment/objc-creation-anchor`、创建或更新 PR、重新打开 PR 时自动运行。同一引用有更新时会取消旧运行。工作流也声明了手动触发，GitHub 要求默认分支上已有该工作流才提供这个入口。只存在于实验分支时用推送触发。

## 两个系统各验证什么

| 任务 | 实际运行 | 如何理解结果 |
| --- | --- | --- |
| Ubuntu 24.04 | Python 3.12 全量测试，Swift 6.0.3，libclang 18.1.1 | OC 测试用真实编译器解析最小声明。安装后先创建 Clang 索引，动态库不匹配会立即报错。 |
| Ubuntu 24.04 | Swift 与 Python 交换票据、Swift 存储检查、SwiftParser 定位和[五万创建点压力测试](build-index.md) | 检查加行后的回查、索引分片和仅一个文件改变时的增量解析。 |
| macOS 15 | 默认 Xcode 构建工作台，系统 Python 全量测试，libclang 18.1.1，票据、存储和 SwiftParser | 在临时目录安装 Apple 芯片对应的绑定与动态库，使用 Mac 的 Objective-C 运行时解析 14 项 OC 创建定位用例。 |
| macOS 15 | 旅行指南和批次展示模型、双 Target 无签名构建 | 检查实际产物中只有指定 App 被注入入口。 |
| macOS 15 | 在临时 iPhone 模拟器上运行两组 UIKit 检查 | 视口测试要求 66 项全部通过。创建定位测试另行核对 OC 和 Swift 标签在两次安装间的源码位置与复拍证明。 |

工作流只请求仓库内容读取权限，检出后不保留凭据。工作台和模拟器应用在本机临时签名，无需个人证书。任务不连接手机，也不调用模型。

## 在模拟器上验证两次安装

双 Target 检查后，[运行脚本](../Tests/run_simulator.py)从已安装的 iOS 17 及以上正式版运行时中选择与当前 Xcode 模拟器 SDK 兼容的最新版本。脚本新建并启动一台临时 iPhone，只用新设备的 UDID 安装测试包，结束时尝试关闭并删除这台设备。找不到兼容运行时会报错。

第一组运行[视口检查](../Tests/ViewportChecks.swift)，覆盖页签、列表锚点、选区、重复实例、重排、手动复拍和导航。即使该组失败，脚本仍会尝试第二组。任一组失败都会使整个步骤失败。

第二组用[独立样例](../Tests/Fixtures/Creation)和临时工作台运行[创建定位检查](../Tests/verify_creation_simulator.py)。Mac 按安装号读取应用内结果，要求首版完成 9 项、新版完成 12 项，再独立核对源码和复拍证明。

1. **首次安装**前，脚本用项目的虚拟文件映射分别编译 OC 和 Swift 源码。[测试应用](../Tests/CreationChecks.swift)截取 UIKit 窗口，按两个标签的边界各提交一条修复标注。两个标签的 `accessibilityIdentifier` 都应为空。Mac 从应用容器同步票据，按原文核对 `price` 和 `title` 的创建行列。
2. 脚本将两处声明各下移一行，更新文案，用同一 Bundle ID 和新安装号**覆盖安装**，保留原票据和底图。结构键应保持稳定，`site` 应变化。旧票据不得精确命中新源码，新帧须能定位到新行。
3. 确认系统拒绝为这两个标签自动复拍后，测试在收件箱中**逐条打开详情**，触发「手动复拍」和「保存复拍」按钮。仅打开预览不能提交。保存后，Mac 用 `Queue.sync` 同步新截图，核对两版安装索引和每条标注的手动复拍证明。状态应停在待验收（`review`）。

测试用固定改动模拟修复，直接触发按钮的 `.touchUpInside` 动作。手指圈选、实际工程编译参数的自动提取、开发签名和真机安装仍需另行验证。

## 如何确认 OC AST 测试确实执行了

两套环境都调用 [CI 测试入口](../Tests/ci_python.py)。先加载同一个 libclang 安装包中的 Python 绑定与原生动态库，再创建索引。找不到库、架构错误或绑定不兼容时，任务会在测试前失败。macOS 使用 `libclang.dylib`，Linux 使用 `libclang.so`。

打开 Python 步骤的日志，查找 `Objective-C AST: 14 passed, 0 skipped`。unittest 的 `Ran` 统计包含跳过项，单看总数可能漏掉整组跳过。入口按用例的实际成功回调计数，少于 14 项成功或该组有跳过时返回非零退出码。普通开发者仍可直接运行 `python3 -m unittest discover -s Tests`，缺少可选绑定时仅跳过相关用例。

[最小 Objective-C 示例](../Tests/test_objc_creation.py#L27-L62)无需 UIKit。Linux 用 GNUstep 2.0 支持 ARC，Mac 使用目标默认的 Apple 运行时。两边保留 ARC 与 MRC 的语法检查。这里的测试参数不能替代 App 自己的 SDK、头文件及宏配置。

## 在本地复现

在仓库根目录执行失败步骤对应的命令。Python 将警告视为错误，先修复最早出现的异常或警告。Swift 测试应使用日志中显示的工具链版本。

在 Linux 上用独立环境安装自带 Python 绑定和动态库的包，避免混用系统库。确保 `swiftc` 已加入 PATH。

```bash
python3.12 -m venv .build/ci-python
source .build/ci-python/bin/activate
python -m pip install --only-binary=:all: libclang==18.1.1
python -B -Werror Tests/ci_python.py
python -B Tests/verify_protocol.py
python -B Tests/verify_store.py
python -B Tests/verify_sites.py
python -B Tests/verify_build_index.py
```

在安装完整 Xcode 的 Apple 芯片 Mac 上，用 `xcodebuild -version` 和 `xcrun swiftc --version` 核对工具链，用 `xcrun simctl list runtimes` 确认有兼容的 iOS 17 或更高版本运行时。单独复现模拟器检查时运行以下三行，无需提前启动设备。

```bash
deps="$(mktemp -d)"
/usr/bin/python3 -m pip install --target "$deps" --only-binary=:all: libclang==18.1.1
PYTHONPATH="$deps" /usr/bin/python3 -B -u Tests/run_simulator.py
```

在同一终端复现其余 macOS 步骤时，沿用上方的临时依赖目录。

```bash
Tools/build-mac
PYTHONPATH="$deps" /usr/bin/python3 -B -Werror Tests/ci_python.py
/usr/bin/python3 -B Tests/verify_protocol.py
/usr/bin/python3 -B Tests/verify_store.py
/usr/bin/python3 -B Tests/verify_sites.py
/usr/bin/python3 -B Tests/verify_guide.py
/usr/bin/python3 -B Tests/verify_batch_ui.py
/usr/bin/python3 -B Tests/verify_targets.py
```

本地只检查视口测试包的编译、链接和临时签名时，可执行 `/usr/bin/python3 -B Tests/verify_viewport.py --build-only`。此命令不会启动模拟器或执行两组运行时检查。
