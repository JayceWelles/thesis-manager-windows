#!/bin/bash
# 把论文管理系统源码打成传给 Mac 的压缩包（在 构建机 上跑）。
# 用法：bash packaging/mac/package_source_for_mac.sh [输出路径]
# 默认输出：~/workspace/thesis-manager/release/thesis-manager-mac-source.zip
#
# 包含：backend/（不含 .venv/缓存）、frontend/dist/（预编译产物）+ frontend
#   package.json 等构建文件、.env.example、packaging/mac/ 全套 Mac 构建文件、
#   BRIEF.md / NOTES.md / BUILD-LOG.md / AUDIT-PHASE1-REAUDIT5.md。
# 不含：.venv、__pycache__、测试缓存、node_modules、data/（本地数据绝不外带）、
#   logs/、dist/、build/、dist-mac/。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$ROOT/release/thesis-manager-mac-source.zip}"
mkdir -p "$(dirname "$OUT")"

cd "$ROOT"
rm -f "$OUT"
zip -r -q "$OUT" . \
  -x 'backend/.venv/*' 'backend/.venv-mac/*' \
  -x '*/__pycache__/*' '*/.pytest_cache/*' '*/.ruff_cache/*' \
  -x 'frontend/node_modules/*' 'frontend/dist/*' \
  -x 'data/*' 'logs/*' 'dist/*' 'build/*' 'dist-mac/*' 'release/*' \
  -x '.git/*' '*.pyc'
# frontend/dist 是预编译产物，必须单独加回来（上面排除了整个 dist/）
zip -r -q "$OUT" frontend/dist
# 校验
unzip -l "$OUT" | tail -3
echo ""
echo "压缩包：$OUT"
ls -lh "$OUT"
sha256sum "$OUT"
