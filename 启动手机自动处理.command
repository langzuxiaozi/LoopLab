#!/bin/zsh
# 使用项目专用的前台进程。关闭此终端即结束监听，不安装登录项或系统服务。
set -eu
cd "${0:A:h}"
export PATH="$PATH:$HOME/.npm-global/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"
if ! command -v node >/dev/null; then
  for node in "$HOME"/.nvm/versions/node/v*/bin/node(NOn); do
    if [[ -x "$node" ]]; then export PATH="$PATH:${node:h}"; break; fi
  done
fi
exec ./Tools/phone-agent listen
