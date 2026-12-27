# LoopLab

**Mark a change on your iPhone and review it on the same screen.**

[简体中文](README.md) · [28-second walkthrough](docs/media/looplab.mp4) · [Offline preview](docs/demo.html) · [Setup and checks](docs/guide.md#english)

LoopLab pairs a macOS workbench with an annotation tool inside an iOS development build. Describe a change on the phone. Once you authorize a Codex session, it can use the screenshot and source locations to edit the project. Your Mac builds and installs the update, then captures the result for review on either device.

[![The Mac workbench compares the original title with its second revision and shows the sample conversation](docs/images/workbench.png)](docs/media/looplab.mp4)

## Send together, review separately

In the Voyage exercise, rename the list heading from “杭州漫游” to “杭州漫步” and the detail heading from “散步笔记” to “漫步手记”. Save a draft on each screen and send both in one batch. Run `Tools/practice --pages` to create an independent project matching the starting screenshots. The main sample now uses “漫游札记” for its detail heading.

| 1 · Mark the list | 2 · Annotate the detail | 3 · Send both notes |
| --- | --- | --- |
| ![List annotation](docs/images/annotate-list.png) | ![Detail annotation](docs/images/annotate-detail.png) | ![Two selected drafts](docs/images/batch.png) |

The Mac builds both edits together. Accept the list, then return just the detail with “Keep the new wording and make the title blue.” Compare the result with either previous version.

| Original | Round 1 · Wording | Round 2 · Color |
| --- | --- | --- |
| ![Original title](docs/images/before.png) | ![Updated title](docs/images/round-one.png) | ![Blue title](docs/images/round-two.png) |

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
- **Sessions and devices.** A project MCP server handles claims, progress and per-item replies. Queues distinguish projects and devices. Writers sharing a source tree run serially. A paired phone can use an optional listener for the current macOS login.
- **Returning to a screen.** LoopLab checks navigation state and approved read-only routes. You may need to navigate back manually. Capturing multiple pages can relaunch the app. LoopLab does not replay business actions.
- **Data and usage.** A note can contain a full-screen capture, source locations and diagnostic context. Enabling Codex can send relevant data to a model service and use account credits. Only use test data you can share.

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
