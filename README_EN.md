# LoopLab

**Mark a change on your iPhone and review it on the same screen.**

[简体中文](README.md) · [Source walkthroughs (Chinese)](docs/learn/README.md) · [28-second walkthrough](docs/media/looplab.mp4) · [Offline preview](docs/demo.html) · [Setup and checks](docs/guide.md#english) · [Developer notes (Chinese)](docs/articles/how-looplab-works.md)

LoopLab is a teaching project that pairs a macOS workbench with an annotation tool inside an iOS development build. Describe a change on the phone. Once you authorize a Codex session, it can use the screenshot and source locations to edit the project. Your Mac builds and installs the update, then captures the result for review on either device.

[![The Mac workbench compares the original title with its second revision and shows the sample conversation](docs/images/workbench.png)](docs/media/looplab.mp4)

## Learn from the source

The [eight chapters and capstone exercise](docs/learn/README.md) are in Chinese. Follow a SwiftUI heading in Voyage and a UIKit price label in Market from the screen back to the code. Each chapter pairs a diagram with source links and an experiment.

| Topic | Chapters |
| --- | --- |
| Build a development app | [01 Linking and startup](docs/learn/01-injection.md) · [02 Syntax analysis](docs/learn/02-syntax.md) · [03 VFS and incremental builds](docs/learn/03-vfs.md) |
| Trace a view to its source | [04 SwiftUI](docs/learn/04-swiftui.md) · [05 UIKit in Swift and Objective-C](docs/learn/05-uikit.md) · [06 Mapping across builds](docs/learn/06-identity.md) |
| Edit and review | [07 MCP and per-item revisions](docs/learn/07-workflow.md) · [08 Device sync and recapture](docs/learn/08-device.md) |

Try chapter 6 on macOS or Linux with Python. Add one comment and observe why an old index can no longer confirm a source line. For a full device exercise, follow the [setup guide](docs/guide.md#english).

## Send together, review separately

In the Voyage exercise, rename the list heading from “杭州漫游” to “杭州漫步” and the detail heading from “散步笔记” to “漫步手记”. Save a draft on each screen and send both in one batch. Run `Tools/practice --pages` to create an independent project matching the starting screenshots. The main sample now uses “漫游札记” for its detail heading.

<p align="center">
  <a href="docs/images/annotate-list.png"><img src="docs/images/annotate-list.png" width="240" alt="The list heading 杭州漫游 selected on the travel guide screen"></a>
  <a href="docs/images/annotate-detail.png"><img src="docs/images/annotate-detail.png" width="240" alt="The heading 散步笔记 selected on the Longjing Village detail screen"></a>
  <a href="docs/images/batch.png"><img src="docs/images/batch.png" width="240" alt="Both drafts selected for a single send"></a>
</p>

The Mac builds both edits together. Accept the list, then return just the detail with “Keep the new wording and make the title blue.” Compare the result with either previous version.

<p align="center">
  <a href="docs/images/before.png"><img src="docs/images/before.png" width="240" alt="Original heading 散步笔记"></a>
  <a href="docs/images/round-one.png"><img src="docs/images/round-one.png" width="240" alt="First review with the new heading 漫步手记"></a>
  <a href="docs/images/round-two.png"><img src="docs/images/round-two.png" width="240" alt="Second review with 漫步手记 in blue"></a>
</p>

The UI is in Chinese. The mobile screenshots show the sample app. The workbench renders a sample conversation. The silent bilingual video uses these screenshots to illustrate the workflow. Its timing does not represent build speed. Open `docs/demo.html` locally to switch between revisions.

## Try a local build

Use an Apple silicon Mac running macOS 15.6 or later, full Xcode and system Python 3. The samples target iOS 17 or later. Run these commands from the repository root. This check requires no iPhone, development signing credentials or Codex account.

```zsh
Tools/build-mac
Tools/loop check-device-build --project Voyage/Voyage.xcworkspace \
  --scheme Voyage --target Voyage --source-root Voyage
open .build/LoopLab.app
```

The first command builds the workbench. The second prints the path of an unsigned Debug app with the overlay. Follow the [setup guide](docs/guide.md#english) to install a development build on a dedicated simulator or paired test device.

## How it works

- **Development builds.** Temporary compiler and linker options target the selected app. No permanent SDK integration is required. A Codex fix can change the authorized source files. Start with a disposable copy.
- **Source mapping.** LoopLab combines available identifiers, SwiftSyntax declarations, view geometry and stable row identities. Ambiguous matches remain candidates.
- **Experimental UIKit creation mapping.** [Swift](docs/swift-uikit-creation.md) and [Objective-C](docs/objc-creation-experiment.md) are independently opt-in. Both preserve existing identifiers. Follow the variable from its creation to find property assignments. Recapture across installs requires manual confirmation.
- **Sessions and devices.** A project MCP server handles claims, progress and per-item replies. Queues distinguish projects and devices. Writers sharing a source tree run serially. A paired phone can use an optional listener for the current macOS login.
- **Returning to a screen.** LoopLab checks navigation state and approved read-only routes. You may need to navigate back manually. Capturing multiple pages can relaunch the app. LoopLab does not replay business actions.
- **Data and usage.** A note can contain a full-screen capture, source locations and diagnostic context. Enabling Codex can send relevant data to a model service and use account credits. Only use test data you can share.

## Troubleshooting

- If several visible instances share the primary identity, you can still ask a question. Select a unique target for a fix. If a changed control no longer exists, choose 放弃本轮复拍 on the phone or Mac to keep the edits and close that capture as unverified.
- Run `Tools/loop diagnostics` for local timing and error categories. For the phone workbench, run `LOOPLAB_DATA="$PWD/.loop/phone" Tools/loop diagnostics`.
- See the Chinese guides to [state transitions and recovery](docs/reliability.md), [interrupted file writes](docs/write-recovery.md), [large indexes and incremental parsing](docs/build-index.md) and [CI coverage](docs/ci.md).

## Implementation notes

[From an iPhone annotation to a Codex edit and back to the same screen](docs/articles/how-looplab-works.md) (in Chinese)

Two annotations changed the same Swift file. I built both edits together, then sent just the detail screen back for a second pass. The walkthrough covers how I matched the screenshots to SwiftUI code, started a Codex turn, and traced 15 missing `Text` markers to a cached build.

[SwiftUI source mapping](docs/articles/how-looplab-works.md#一个-swiftui-的-text-对应哪行代码) · [Debugging incremental builds](docs/articles/how-looplab-works.md#索引里有-15-个-text编译出来一个都没有) · [Reproduce the example](docs/articles/how-looplab-works.md#在本地复现这个例子)

## Explore the repository

| Path | Purpose |
| --- | --- |
| [Mac](Mac/) · [Shared](Shared/) | Project selection, device management, conversations and review |
| [Overlay](Overlay/) | Annotation editor, drafts, inbox and screen restoration |
| [Tools](Tools/) · [Skills](Skills/) | Builds, source mapping, transfer, MCP and Codex sessions |
| [Demo](Demo/) · [Voyage](Voyage/) · [Bookshelf](Bookshelf/) · [Market](Market/) | Cart, travel guide, mixed-language bookshelf and multi-page market |
| [Tests](Tests/) | Unit tests, fixtures, Xcode integration checks and UI tests |

[Checks and troubleshooting](docs/guide.md#checks) · [中文说明](README.md)

## License

LoopLab is released under the [MIT License](LICENSE).
