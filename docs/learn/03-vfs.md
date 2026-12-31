# 第 3 章　虚拟源码替换

[课程目录](README.md) · [上一章](02-syntax.md) · [下一章](04-swiftui.md)

[一次真实的排查记录](../articles/how-looplab-works.md#索引里有-15-个-text编译出来一个都没有)里，Voyage 的本轮索引有 15 个无 ID 的 `Text`。打开临时 Swift 文件，标记也都在。可是搜索 App 的二进制，15 个标记一个都找不到。假如语法分析已经成功，问题还可能出在哪儿？

沿着 `Text("杭州漫游").font(.headline)` 追一次构建。先看编译器读的是哪一份文件，再看它有没有理由重新编译。

```mermaid
flowchart TD
    A["原始源码与解析位置"] --> B["拼接带标记的副本"]
    A --> C["按构建号保存源码索引"]
    B --> D["VFS 将原路径映射到副本"]
    B --> E["对映射输入计算摘要"]
    D --> F["宿主编译参数"]
    E --> F
    F --> G["生成目标文件并链接"]
    G --> H["核对最终产物中的标记"]
    C --> H
```

## 1. 同一个路径，怎样读到另一份内容

编译器打开文件时，可以通过 LLVM 的虚拟文件系统（VFS）查找路径。Overlay 给这层查找额外提供一个映射表。下面是 [swift-map.json 的写入逻辑](../../Tools/instrument.py#L336-L343)对应的一份示意数据，路径经过简化。

```json
{
  "version": 0,
  "use-external-names": false,
  "roots": [
    {
      "type": "file",
      "name": "/Demo/Voyage/JournalView.swift",
      "external-contents": "/Cache/mapped/JournalView.swift"
    }
  ]
}
```

传给编译器的输入路径仍然是 `name`。命中映射时，文件内容来自 `external-contents`。`use-external-names` 设为 `false` 让 VFS 对外保留虚拟路径名称。磁盘上的原文件、编辑器和没有传这张表的编译任务都不会自动改读副本。

另一份 JSON 是 `sources/<build>.json`。小工程的版本 2 直接用 `sites` 保存原文件、行列、源码摘要等信息。大工程的版本 3 在这里放清单，按位置键前缀找到对应分片。前者回答“这次编译打开哪个文件”，后者回答“设备报告的位置对应哪份原文”。索引可以在 Xcode 开始编译前就生成，因此不能用它证明 App 已经包含新标记。

[swift_flags](../../Tools/instrument.py#L270-L292) 是两种语言的共同入口。它要求存在 `sourceRoot`，并向 [scoped_sources](../../Tools/target_scope.py#L261-L286) 请求 `app_only=True`。已登记的多模块工程只取宿主成员，组件可以参与静态检索而不参与本轮注入。未登记时仍有原来的 SwiftUI 扫描路径，Swift UIKit 和 OC 创建实验均不据此扩大范围。没有可用条目时返回空参数列表，第 1 章的两个链接输入仍由[调用方](../../Tools/target.py#L506-L514)单独添加。

## 2. Swift 为什么采用插入操作

把 [Voyage 标题](../../Voyage/Voyage/JournalView.swift#L374-L380)变成下面的效果。这里缩短了字符串，并省略行末以外的辅助定义。

```swift
Text("杭州漫游").font(.headline).__ll6View("位置与行号", "结构键")
```

原始文件里已有两个可靠坐标，一个在 `Text` 开头，一个在 `.font(.headline)` 末尾。前者参与计算位置编号，后者负责插入。对 Swift UIKit 的 `let price = UILabel()` 则要分别在 `UILabel()` 的前后插入包装函数起点和附加参数。直接替换整个父表达式可能覆盖子控件已有的编辑。

[transform 末尾的拼接循环](../../Tools/instrument.py#L150-L173)如下。

```python
parts, offset = [], 0
for start, end, data in sorted(edits):
    if start < offset:
        raise Problem("Swift 定位标记发生重叠，已停止开发构建")
    parts.extend([raw[offset:start], data])
    offset = end
```

`offset` 表示原文已消费到哪里。若 `start == end`，先复制未处理原文，再追加新字节，原文在该位置没有被消耗。若 `start < end`，这段区间被新字节替换。所有坐标都相对同一份原文，不需要为每次插入重新计算后续坐标。

循环后补上剩余原文，按需追加 [SwiftUI 辅助定义](../../Tools/Marker.swift)或 [UIKit 辅助定义](../../Tools/UIKitMarker.swift)。原业务部分保留原来的换行，插入点之后的列号可能变化，文件总长度也会增加。读索引时要回到原文核对。

[写入前的检查](../../Tools/instrument.py#L304-L323)会拒绝重复位置、指向其他路径的链接和与解析快照不一致的当前原文。这样，即使有人在解析结束后保存了新版本，也不会用旧坐标悄悄覆盖新内容。副本内容相同时跳过重写，减少无意义的时间戳变化。

## 3. OC 为什么要把语句压成短宏

[Market 的标题与价格](../../Market/Market/ProductController.m#L28-L35)展示了两种需求。标题要在原有 ID 赋值执行后记录当前值。价格没有 ID，要在声明执行后记录刚创建的对象。OC 还要顾及依赖扫描和预处理所看到的字节偏移，替身中的语句必须与原语句等长。

[创建定位器](../../Tools/objc_creation.py#L185-L204)给每条局部声明生成 `LLC_` 加 16 位十六进制位置编号。实例变量的赋值可能短到只有 `_v=[UIView new];` 这 16 字节。于是同样的 64 位位置编号用 13 个 Base32 字符表示，加上前缀 `LL` 和分号刚好 16 字节。再短就跳过。替换在[这一行](../../Tools/objc_creation.py#L232-L248)完成。

```python
mapped[begin:end] = macro.ljust(end-begin-1) + b";"
```

`ljust` 将宏名右侧补空格，预留最后一个字节给分号。真正的语句放在头文件里，预处理时再展开。下例是展开效果示意，省略函数声明和指针转换。

```objc
UILabel *price = [UILabel new];
LoopLabBindCreation(price, "site", "key");
price.text = TidePriceString([self.product[@"cents"] integerValue]);
```

如果把前两行包在 `do { ... } while (0)` 中，第三行就访问不到 `price`。因此创建宏必须保留原作用域。[显式 ID 赋值宏](../../Tools/objc_sites.py#L36-L86)没有这个限制，可以用单语句包装保护外层 `if/else`，并让原右值只求值一次。ARC 分支通过 `__bridge` 转换指针，MRC 分支使用普通转换。

[合并逻辑](../../Tools/objc_sites.py#L127-L174)让两种变换都基于同一份原文计算，然后逐字节合并。如果创建变换想修改的字节已经被 ID 变换改变，就停止。这里能直接按下标合并，依赖的正是等长约束。

## 4. 让 Xcode 察觉虚拟文件变了

回到开头的 15 个 `Text`。那次只更新了解析规则，原始业务源码与 `swift-map.json` 的路径都没变。构建系统复用了旧的目标文件。要让它知道副本变了，就需要让变化体现在它能跟踪的输入上。

上章的 Swift 语法缓存只负责提取语法位置。试着设想只改了 `Marker.swift`，业务文件原文和语法位置都没变，实际交给编译器的副本却已经变化。因此即使语法缓存命中，也要重新计算映射内容摘要。可用[大工程增量实验](../build-index.md)比较语法解析和编译缓存各自观察的输入。

[每个文件贡献两项数据](../../Tools/instrument.py#L315-L323)，分别是带终止符的原路径与完整副本的固定长度摘要。

```python
inputs_digest.update(str(original).encode() + b"\0")
inputs_digest.update(hashlib.sha256(content).digest())
```

摘要还包括 OC 宏头文件和必要的路径别名。安装 UUID 刻意留在外面。[最终参数](../../Tools/instrument.py#L344-L361)沿用第 1 章的范围键，只给宿主追加以下选项。

| 编译器 | 参数示意 | 作用 |
| --- | --- | --- |
| Swift | `-vfsoverlay <map> -DLOOPLAB_VFS_<摘要>` | 加载映射，增加编译条件 |
| Clang | `-ivfsoverlay <map> -imacros <header> -DLOOPLAB_VFS_<摘要>=1` | 有 OC 宏头时加载映射和宏定义 |

代码无需写 `#if LOOPLAB_VFS_...`。编译条件本身就是构建输入。同一映射换个安装号，这组参数保持不变。只改辅助函数实现，完整副本摘要就会变化。这是宿主级的编译参数，不能保证只重编一个文件。

`-imacros` 还有一个优点。它只保留宏，避免抢占工程用于查找预编译头 `.gch` 的首个 `-include`。因此绑定函数的声明要写进会被展开的宏体，放在头文件普通文本中会被丢掉。

另一类故障在全新构建也会出现。Xcode 可能使用 `/tmp/...`，映射里却写着 `/private/tmp/...`。[路径补齐函数](../../Tools/instrument.py#L218-L241)根据 `SRCROOT` 或 `PROJECT_DIR` 找到物理根目录，只给已在映射里的成员补充别名，逐一确认仍指向同一文件。别名也参与摘要，避免继续复用旧映射。

## 动手实验　只变解析结果，观察编译参数

从仓库根目录运行，只需 Python 3.10+。实验在临时目录里模拟解析器先识别一个标题、再识别两个标题，调用真实的替身写入、索引生成和参数计算函数，不需要安装 Xcode。

```sh
PYTHONPATH=Tools python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json, os
import common, instrument

raw = b'import SwiftUI\nstruct Demo: View { var body: some View { Text("A"); Text("B") } }\n'
def site(i):
    return dict(start=i, end=i+4, argument=raw.index(b")", i)+1,
                line=2, column=i-raw.rfind(b"\n", 0, i), parts=[],
                owner=["body", "Demo"], constructor="Text")

with TemporaryDirectory() as tmp, patch.dict(os.environ, {
    "LOOPLAB_SWIFT_UIKIT_CREATION": "0", "LOOPLAB_OBJC_AST_ARGUMENTS": ""
}):
    folder = Path(tmp).resolve() / "App"
    folder.mkdir()
    cache = folder.parent / "Build"
    source = folder / "Title.swift"
    source.write_bytes(raw)
    config = dict(project=str(folder), sourceRoot=str(folder))
    a, b = site(raw.index(b"Text")), site(raw.rindex(b"Text"))

    def run(rows):
        build = common.identifier()
        with patch.object(instrument, "parse", return_value=[rows]):
            flags = instrument.swift_flags(config, {"LOOPLAB_SCOPE": "TEST"}, cache, build)
        index = json.loads((cache / "sources" / (build + ".json")).read_text())
        copy = (cache / "mapped" / "Title.swift").read_bytes()
        calls = copy.splitlines()[1].count(b".__ll6View(")
        assert calls == len(index["sites"]) == len(rows)
        print(len(index["sites"]), calls, flags[0][-12:])
        return flags

    old, new, again = run([a]), run([a, b]), run([a, b])
    assert old[0] != new[0] and old[1:] == new[1:] and new == again
    assert source.read_bytes() == raw
PY
```

前两列分别是索引条目数和副本第二行里的调用数，预期依次为 `1 1`、`2 2`、`2 2`。试试去掉 `splitlines()[1]`，你会多算一次，因为[追加的辅助定义](../../Tools/Marker.swift#L31-L40)自己也调用了这个方法。末列显示摘要末尾 12 位，应先变一次，再保持不变。临时目录路径也参与计算，跨次启动脚本无需比较具体数字。

若索引与副本一致，App 里却找不到对应标记，先对照真实编译命令中的路径与 `roots[].name`，再比较两轮编译条件。装有 Xcode 的 Mac 可进一步阅读并运行 `python3 -B Tests/verify_incremental.py`。[这项验收](../../Tests/verify_incremental.py#L15-L55)在 `.build` 下复制 Voyage，连续执行旧规则、新规则和重复构建，检查未签名主程序及可能存在的 `Voyage.debug.dylib` 中是否包含本轮位置与标题键。上面的 Python 实验只验证输入变化，无法替代这一步。

**检查一次失败的构建。** 将[阶段记录](../../Tools/operation_log.py)中的 `mapping` 与 `xcodebuild` 分开看。前者失败，先看源码快照和索引能否写入。前者成功而后者失败，再看编译诊断。若已经完成映射，清理语法缓存也不会改变同一份源码里的类型错误。

**思考题**　如果只对 `swift-map.json` 本身计算摘要，为什么可能重现开头的故障？

**参考答案**　映射表只记录原路径与副本路径。替换副本内容时，两条路径可以完全不动。要捕获这类变化，就要把副本内容本身纳入编译输入。下一章继续追踪 SwiftUI 修饰符如何把源码位置带到屏幕。

[下一章 · SwiftUI 精确定位](04-swiftui.md)
