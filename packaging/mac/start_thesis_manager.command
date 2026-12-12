#!/bin/bash
# 论文管理系统 v1.0.0 — 便携版双击启动脚本（macOS）
# 放在 ThesisManager-portable/ 文件夹里，Finder 里双击即运行。
# 作用：启动后端（127.0.0.1:8765），自动打开浏览器；关掉终端窗口即停服。
# 数据保存在 ~/Library/Application Support/ThesisManager/（卸载不删数据）。

DIR="$(cd "$(dirname "$0")" && pwd)"
export THESIS_ENV=production
export THESIS_HOST=127.0.0.1
export THESIS_PORT="${THESIS_PORT:-8765}"
export THESIS_DATA_DIR="$HOME/Library/Application Support/ThesisManager"

cd "$DIR/backend" || { echo "找不到 backend 目录：$DIR/backend"; read -p "按回车退出"; exit 1; }

if [ ! -x "$DIR/.venv-mac/bin/python" ]; then
  echo "找不到虚拟环境 $DIR/.venv-mac"
  echo "请先在源码根目录跑一次：bash packaging/mac/build_mac.sh"
  read -p "按回车退出"
  exit 1
fi

# 浏览器稍后自动打开
(sleep 3; open "http://127.0.0.1:${THESIS_PORT}/") &
echo "论文管理系统正在启动：http://127.0.0.1:${THESIS_PORT}/"
echo "关掉这个终端窗口即停止服务。"
"$DIR/.venv-mac/bin/python" -m app.run
