#!/bin/zsh
# 只打开独立真机配置的工作台，不安装、启动或切换任何手机应用。
# 与模拟器的默认 .loop 目录分开，两个窗口能分别查看各自的历史。
set -euo pipefail
cd "${0:A:h}"
if [[ ! -x .build/LoopLab.app/Contents/MacOS/LoopLab ]]; then
    Tools/build-mac
fi
open -n --env "LOOPLAB_DATA=$PWD/.loop/phone" "$PWD/.build/LoopLab.app"
