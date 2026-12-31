# 从一次提交读懂自动回归

打开 GitHub 的 **Actions → LoopLab regression**，按提交 SHA 找到对应运行。先看失败的是哪个系统，再展开第一个失败的步骤。两个系统并行执行，可以分别查看日志。

[工作流定义](../.github/workflows/regression.yml)只在推送到 `experiment/objc-creation-anchor`、创建或更新 PR、重新打开 PR 时自动运行。同一引用有更新时会取消旧运行。工作流也声明了手动触发，GitHub 要求默认分支上已有该工作流才提供这个入口。只存在于实验分支时用推送触发。

## 两个系统各验证什么

| 任务 | 实际运行 | 如何理解结果 |
| --- | --- | --- |
| Ubuntu 24.04 | Python 3.12 全量测试，Swift 6.0.3，libclang 18.1.1 | OC 测试用真实编译器解析最小声明。安装后先创建 Clang 索引，动态库不匹配会立即报错。 |
| Ubuntu 24.04 | Swift 与 Python 交换票据、Swift 存储检查、SwiftParser 定位和[五万创建点压力测试](build-index.md) | 检查加行后的回查、索引分片和仅一个文件改变时的增量解析。 |
| macOS 15 | 默认 Xcode 构建工作台，系统 Python 全量测试，重复验证票据、存储和 SwiftParser | 观察 Apple 工具链差异。未安装可选 Clang 绑定时，OC AST 用例在 Mac 上会标为跳过，Linux 负责覆盖。 |
| macOS 15 | 旅行指南和批次展示模型、UIKit 测试应用编译、双 Target 无签名构建 | `--build-only` 检查模拟器 SDK 下的编译与链接。双 Target 检查实际产物中只有指定 App 被注入入口。 |

工作流只请求仓库内容读取权限，检出后不保留凭据。工作台和模拟器应用在本机临时签名，无需个人证书。任务不部署、不启动模拟器、不连接手机、不调用模型。触摸选区、移动后复拍、真实签名与安装仍需单独验证。

## 在本地复现

在仓库根目录执行失败步骤对应的命令。Python 将警告视为错误，先修复最早出现的异常或警告。Swift 测试应使用日志中显示的工具链版本。

在 Linux 上用独立环境安装自带 Python 绑定和动态库的包，避免混用系统库。确保 `swiftc` 已加入 PATH。

```bash
python3.12 -m venv .build/ci-python
source .build/ci-python/bin/activate
python -m pip install --only-binary=:all: libclang==18.1.1
export LOOPLAB_LIBCLANG="$(python -c 'from pathlib import Path; from clang import cindex; print(Path(cindex.__file__).parent / "native/libclang.so")')"
python -B -Werror -m unittest discover -s Tests -v
python -B Tests/verify_protocol.py
python -B Tests/verify_store.py
python -B Tests/verify_sites.py
python -B Tests/verify_build_index.py
```

在安装完整 Xcode 的 Apple 芯片 Mac 上，先用 `xcodebuild -version` 和 `xcrun swiftc --version` 核对当前选择的工具链。

```bash
Tools/build-mac
/usr/bin/python3 -B -Werror -m unittest discover -s Tests -v
/usr/bin/python3 -B Tests/verify_protocol.py
/usr/bin/python3 -B Tests/verify_store.py
/usr/bin/python3 -B Tests/verify_sites.py
/usr/bin/python3 -B Tests/verify_guide.py
/usr/bin/python3 -B Tests/verify_batch_ui.py
/usr/bin/python3 -B Tests/verify_viewport.py --build-only
/usr/bin/python3 -B Tests/verify_targets.py
```
