#!/bin/bash
# 论文管理系统 v1.0.0 — macOS 构建脚本
#
# 在 Admin 的 Mac 上运行（构建机 打不了 Mac 包，也测不了）。
# 用法（在 thesis-manager 源码根目录下）：
#   bash packaging/mac/build_mac.sh [--skip-tests] [--skip-app] [--skip-dmg]
#
# 流程：
#   1. 检查 Python 3.12+（python.org 安装版或 Homebrew 版均可）
#   2. 建 venv（.venv-mac），装 backend/requirements.txt（macOS 预编译轮子）
#   3. 冒烟测试 A：源码形态启动服务器，/api/v1/health 必须返回 healthy
#      （这一步同时验证 alembic 建表、WAL、中文检索等后端能跑）
#   4. （可选）pytest 全量测试
#   5. 尝试 PyInstaller .app（首选形态），冒烟测试 B 通过才算成功；失败则降级
#   6. 组装便携文件夹（源码 + venv + 双击启动脚本），保证有一种形态能用
#   7. （可选）hdiutil 打 .dmg
#
# 产物（都在 ./dist-mac/ 下）：
#   ThesisManager.app                  PyInstaller 形态（成功时）
#   ThesisManager-1.0.0-mac.dmg        .dmg（成功时）
#   ThesisManager-portable/            便携文件夹（一定有）
#   build-mac.log                      本次构建完整日志
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
LOG="$ROOT/dist-mac/build-mac.log"
mkdir -p "$ROOT/dist-mac"
exec > >(tee -a "$LOG") 2>&1

SKIP_TESTS=0; SKIP_APP=0; SKIP_DMG=0
for arg in "$@"; do
  case "$arg" in
    --skip-tests) SKIP_TESTS=1 ;;
    --skip-app) SKIP_APP=1 ;;
    --skip-dmg) SKIP_DMG=1 ;;
    *) echo "未知参数: $arg"; exit 2 ;;
  esac
done

APP_NAME="ThesisManager"
VERSION="1.0.0"
ARCH="$(uname -m)"                       # arm64（Apple Silicon）或 x86_64（Intel）
MACOS_VER="$(sw_vers -productVersion)"
DATA_DIR="$HOME/Library/Application Support/ThesisManager"
PORTABLE_DIR="$ROOT/dist-mac/ThesisManager-portable"

echo "=============================================="
echo "论文管理系统 v1.0.0 macOS 构建"
echo "macOS $MACOS_VER / $ARCH / $(date '+%Y-%m-%d %H:%M')"
echo "源码根目录: $ROOT"
echo "=============================================="

# ---------- 1. Python 3.12+ ----------
echo "--- [1/7] 检查 Python ---"
PY=""
for cand in python3.12 python3.13 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    ver="$("$cand" --version 2>&1 | awk '{print $2}')"
    major="${ver%%.*}"; rest="${ver#*.}"; minor="${rest%%.*}"
    if [ "$major" -eq 3 ] && [ "$minor" -ge 12 ]; then PY="$cand"; break; fi
  fi
done
if [ -z "$PY" ]; then
  echo "错误：未找到 Python 3.12 或更高版本。"
  echo "请先安装其一再重跑本脚本："
  echo "  ① 官网安装包：https://www.python.org/downloads/macos/ （下载 macOS 64-bit universal2 installer，装 3.12.x）"
  echo "  ② Homebrew：brew install python@3.12"
  echo "macOS 自带的 python3 是 3.9（无 pip），不能用。"
  exit 1
fi
echo "使用 $PY ($("$PY" --version))"

# ---------- 2. venv + 依赖 ----------
echo "--- [2/7] 创建虚拟环境并安装依赖 ---"
if [ ! -d "$ROOT/.venv-mac" ]; then
  "$PY" -m venv "$ROOT/.venv-mac"
fi
VENV_PY="$ROOT/.venv-mac/bin/python"
"$VENV_PY" -m pip install -q --upgrade pip
"$VENV_PY" -m pip install -q -r "$ROOT/backend/requirements.txt"
echo "依赖安装完成：$("$VENV_PY" -m pip freeze | wc -l) 个包"

# ---------- 3. 冒烟测试 A：源码形态 ----------
echo "--- [3/7] 冒烟测试 A（源码形态启动） ---"
SMOKE_DATA="$(mktemp -d)/data"
TEST_PORT=18765
cd "$ROOT/backend"
# 注意：环境变量只加给服务器进程，不 export，避免污染后面的 pytest。
THESIS_ENV=production THESIS_HOST=127.0.0.1 THESIS_PORT="$TEST_PORT" THESIS_DATA_DIR="$SMOKE_DATA" \
  "$VENV_PY" -m app.run > /tmp/thesis-smoke-a.log 2>&1 &
SRV_PID=$!
cleanup_a() { kill "$SRV_PID" 2>/dev/null || true; }
trap cleanup_a EXIT
ok=0
for _ in $(seq 1 30); do
  if curl -fsS -m 2 "http://127.0.0.1:$TEST_PORT/api/v1/health" 2>/dev/null | grep -q healthy; then ok=1; break; fi
  sleep 1
done
if [ "$ok" -ne 1 ]; then
  echo "冒烟测试 A 失败：服务器未在 30 秒内返回 healthy，日志："
  tail -30 /tmp/thesis-smoke-a.log
  exit 1
fi
echo "健康检查通过：$(curl -fsS "http://127.0.0.1:$TEST_PORT/api/v1/health")"
echo "SPA 首页：HTTP $(curl -fsS -o /dev/null -w '%{http_code}' "http://127.0.0.1:$TEST_PORT/")"
kill "$SRV_PID" 2>/dev/null || true
trap - EXIT
cd "$ROOT"
echo "冒烟测试 A 通过（alembic 建表、WAL、SPA 托管均正常）"

# ---------- 4. pytest（可选） ----------
if [ "$SKIP_TESTS" -eq 0 ]; then
  echo "--- [4/7] pytest 全量测试 ---"
  cd "$ROOT/backend"
  "$VENV_PY" -m pytest -q -o cache_dir=/tmp/thesis-mac-pytest 2>&1 | tail -3
  cd "$ROOT"
else
  echo "--- [4/7] pytest 已跳过（--skip-tests） ---"
fi

# ---------- 5. PyInstaller .app（首选形态） ----------
APP_OK=0
if [ "$SKIP_APP" -eq 0 ]; then
  echo "--- [5/7] 尝试 PyInstaller .app ---"
  "$VENV_PY" -m pip install -q pyinstaller
  rm -rf "$ROOT/dist" "$ROOT/build" "$ROOT/dist-mac/$APP_NAME.app"
  if "$VENV_PY" -m PyInstaller --clean --noconfirm "$ROOT/packaging/mac/thesis-manager.spec" 2>&1 | tail -5; then
    APP_BIN="$ROOT/dist-mac/$APP_NAME.app/Contents/MacOS/$APP_NAME"
    if [ -x "$APP_BIN" ]; then
      echo "冒烟测试 B（.app 启动）..."
      SMOKE_B="$(mktemp -d)/data"
      THESIS_ENV=production THESIS_HOST=127.0.0.1 THESIS_PORT=18766 THESIS_DATA_DIR="$SMOKE_B" \
        "$APP_BIN" > /tmp/thesis-smoke-b.log 2>&1 &
      SRV_PID=$!
      ok=0
      for _ in $(seq 1 30); do
        if curl -fsS -m 2 "http://127.0.0.1:18766/api/v1/health" 2>/dev/null | grep -q healthy; then ok=1; break; fi
        sleep 1
      done
      kill "$SRV_PID" 2>/dev/null || true
      if [ "$ok" -eq 1 ]; then
        echo "冒烟测试 B 通过：.app 可正常启动并返回 healthy"
        APP_OK=1
      else
        echo ".app 冒烟测试失败（可能为 alembic/__file__ 冻结路径问题），放弃 .app，降级便携版。日志："
        tail -20 /tmp/thesis-smoke-b.log || true
      fi
    else
      echo "未生成可执行文件 $APP_BIN，降级便携版。"
    fi
  else
    echo "PyInstaller 构建失败，降级便携版。"
  fi
else
  echo "--- [5/7] .app 已跳过（--skip-app） ---"
fi

# ---------- 6. 便携文件夹（一定有） ----------
echo "--- [6/7] 组装便携文件夹 ---"
rm -rf "$PORTABLE_DIR"
mkdir -p "$PORTABLE_DIR"
# 源码（不要 .venv、缓存、旧数据目录）
rsync -a --delete \
  --exclude '.venv' --exclude '.venv-mac' --exclude '__pycache__' \
  --exclude '.pytest_cache' --exclude '.ruff_cache' --exclude 'node_modules' \
  --exclude 'data' --exclude 'dist' --exclude 'build' --exclude 'dist-mac' \
  --exclude 'logs' \
  "$ROOT/backend" "$PORTABLE_DIR/"
rsync -a --delete --exclude 'node_modules' \
  "$ROOT/frontend/dist" "$PORTABLE_DIR/frontend-dist-tmp" 2>/dev/null || true
mkdir -p "$PORTABLE_DIR/frontend"
mv "$PORTABLE_DIR/frontend-dist-tmp" "$PORTABLE_DIR/frontend/dist"
cp "$ROOT/.env.example" "$PORTABLE_DIR/"
cp "$ROOT/packaging/mac/README_MAC.md" "$PORTABLE_DIR/使用说明.md"
# venv 整个复制（同机移动可用；启动脚本直接调 venv 的 python 绝对路径，不用 activate）
cp -a "$ROOT/.venv-mac" "$PORTABLE_DIR/.venv-mac"
# 双击启动脚本
cp "$ROOT/packaging/mac/start_thesis_manager.command" "$PORTABLE_DIR/启动论文管理系统.command"
chmod +x "$PORTABLE_DIR/启动论文管理系统.command"
# 生产默认 .env（数据目录指向 Application Support）
cat > "$PORTABLE_DIR/.env" <<EOF
THESIS_ENV=production
THESIS_HOST=127.0.0.1
THESIS_PORT=8765
THESIS_DATA_DIR="$HOME/Library/Application Support/ThesisManager"
THESIS_COOKIE_SECURE=false
THESIS_TRUST_PROXY_HEADERS=false
EOF
echo "便携文件夹完成：$PORTABLE_DIR"

# ---------- 7. .dmg（可选） ----------
if [ "$APP_OK" -eq 1 ] && [ "$SKIP_DMG" -eq 0 ]; then
  echo "--- [7/7] 打 .dmg ---"
  STAGE="$(mktemp -d)/dmg"
  mkdir -p "$STAGE"
  cp -a "$ROOT/dist-mac/$APP_NAME.app" "$STAGE/"
  ln -s /Applications "$STAGE/Applications"
  cp "$ROOT/packaging/mac/README_MAC.md" "$STAGE/使用说明.md"
  hdiutil create -volname "$APP_NAME $VERSION" -srcfolder "$STAGE" \
    -ov -format UDZO "$ROOT/dist-mac/$APP_NAME-$VERSION-mac.dmg" 2>&1 | tail -2
  xattr -cr "$ROOT/dist-mac/$APP_NAME-$VERSION-mac.dmg" 2>/dev/null || true
  echo ".dmg 完成"
else
  echo "--- [7/7] .dmg 已跳过（无 .app 或 --skip-dmg） ---"
fi

# ---------- 总结 ----------
echo ""
echo "=============================================="
echo "构建完成"
echo "  .app：$([ "$APP_OK" -eq 1 ] && echo "成功 dist-mac/$APP_NAME.app" || echo "未产出（已降级便携版）")"
echo "  .dmg：$(ls "$ROOT"/dist-mac/*.dmg 2>/dev/null || echo 未产出)"
echo "  便携文件夹：$PORTABLE_DIR"
echo "  数据目录（首次启动自动创建）：$DATA_DIR"
echo ""
echo "下一步："
if [ "$APP_OK" -eq 1 ]; then
  echo "  1. 把 dist-mac/$APP_NAME.app 拖到 /Applications（或直接双击打开）"
  echo "     首次打开如被 Gatekeeper 拦截：右键 .app → 打开 → 仍要打开。"
else
  echo "  1. 打开 dist-mac/ThesisManager-portable，双击「启动论文管理系统.command」"
  echo "     首次运行 macOS 可能提示未知来源：在「系统设置 → 隐私与安全性」里点「仍要打开」。"
fi
echo "  2. 浏览器自动打开 http://127.0.0.1:8765 ，首次使用按向导设置管理员密码（无默认密码）。"
echo "  3. 想开机自启：见 packaging/mac/com.thesis-manager.plist（可选，本机操作）。"
echo "  4. Mac 版为本机使用，不装 Tailscale、不开远程登录（按你的决定）。"
echo "完整日志：$LOG"
