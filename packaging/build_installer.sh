#!/usr/bin/env bash
# Reproducible Windows v1.0.0 NSIS installer build script for Thesis Manager (Phase 1).
# - Stores all downloads, caches, temp files, and staging under $HOME (VM-reset safe; never relies on /tmp).
# - Enforces 100% pure-ASCII paths in staging & OutFile to avoid makensis 3.09 segfaults on non-ASCII filenames.
# - Restores Chinese filenames at install time via NSIS `File /oname=...` and renames the final installer via `mv`.
# - Never modifies backend/, frontend/, BRIEF.md, GEMINI-REVIEW.md, or AUDIT-*.md.

set -euo pipefail

export TMPDIR="${HOME}/.tmp"
mkdir -p "${TMPDIR}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PACKAGING_DIR="${REPO_ROOT}/packaging"
RELEASE_DIR="${REPO_ROOT}/release"

CACHE_ROOT="${HOME}/.cache/thesis-manager-pkg"
PY_CACHE_DIR="${CACHE_ROOT}/python"
WHEELS_CACHE_DIR="${CACHE_ROOT}/wheels_win"
WINSW_CACHE_DIR="${CACHE_ROOT}/winsw"
STAGING_DIR="${CACHE_ROOT}/staging"

VERSION="1.0.0"
PYTHON_VER="3.12.10"
PYTHON_ZIP_NAME="python-${PYTHON_VER}-embed-amd64.zip"
PYTHON_URL="https://www.python.org/ftp/python/${PYTHON_VER}/${PYTHON_ZIP_NAME}"
WINSW_VER="v2.14.0"
WINSW_BIN_NAME="WinSW.NET462.exe"
WINSW_URL="https://github.com/winsw/winsw/releases/download/${WINSW_VER}/${WINSW_BIN_NAME}"
WINSW_LICENSE_URL="https://raw.githubusercontent.com/winsw/winsw/${WINSW_VER}/LICENSE.txt"

OUT_ASCII="${RELEASE_DIR}/ThesisManager-${VERSION}-win64-setup.exe"
OUT_FINAL="${RELEASE_DIR}/论文管理系统-v${VERSION}-win64-安装程序.exe"

PIP_BIN="${REPO_ROOT}/backend/.venv/bin/pip"
PY_HOST="${REPO_ROOT}/backend/.venv/bin/python"

echo "=== [1/7] Checking prerequisites ==="
for cmd in makensis 7z curl unzip sha256sum; do
  command -v "${cmd}" >/dev/null 2>&1 || { echo "ERROR: missing required command: ${cmd}" >&2; exit 1; }
done
[[ -x "${PIP_BIN}" ]] || { echo "ERROR: missing backend/.venv/bin/pip" >&2; exit 1; }
[[ -f "${REPO_ROOT}/frontend/dist/index.html" ]] || { echo "ERROR: frontend/dist/index.html missing!" >&2; exit 1; }

mkdir -p "${PY_CACHE_DIR}" "${WHEELS_CACHE_DIR}" "${WINSW_CACHE_DIR}" "${RELEASE_DIR}"

echo "=== [2/7] Fetching Python ${PYTHON_VER} Embeddable (win_amd64) & WinSW ${WINSW_VER} ==="
if [[ ! -f "${PY_CACHE_DIR}/${PYTHON_ZIP_NAME}" ]]; then
  curl -fSL "${PYTHON_URL}" -o "${PY_CACHE_DIR}/${PYTHON_ZIP_NAME}"
fi
if [[ ! -f "${WINSW_CACHE_DIR}/${WINSW_BIN_NAME}" ]]; then
  curl -fSL "${WINSW_URL}" -o "${WINSW_CACHE_DIR}/${WINSW_BIN_NAME}"
fi
if [[ ! -f "${WINSW_CACHE_DIR}/LICENSE-WinSW.txt" ]]; then
  curl -fSL "${WINSW_LICENSE_URL}" -o "${WINSW_CACHE_DIR}/LICENSE-WinSW.txt"
fi

echo "=== [3/7] Preparing win_amd64 binary wheels (covering backend/requirements.txt + Windows markers + pip) ==="
WHEELS_HELPER="${PACKAGING_DIR}/scripts/win_wheels_helper.py"
REQ_STAMP_FILE="${WHEELS_CACHE_DIR}/.reqs.sha256"
REQ_FINGERPRINT="$("${PY_HOST}" "${WHEELS_HELPER}" fingerprint --requirements "${REPO_ROOT}/backend/requirements.txt")"

if "${PY_HOST}" "${WHEELS_HELPER}" check-cache \
  --wheels-dir "${WHEELS_CACHE_DIR}" \
  --requirements "${REPO_ROOT}/backend/requirements.txt" \
  --self-check "${PACKAGING_DIR}/scripts/self_check.py"; then
  echo "Wheel cache matches backend/requirements.txt and satisfies full Windows 3.12 closure; skipping download."
  if [[ ! -f "${REQ_STAMP_FILE}" ]] && [[ -w "${WHEELS_CACHE_DIR}" ]]; then
    printf "%s\n" "${REQ_FINGERPRINT}" > "${REQ_STAMP_FILE}"
  fi
else
  echo "Wheel cache missing or out-of-date; rebuilding from backend/requirements.txt..."
  rm -f "${WHEELS_CACHE_DIR}"/*.whl "${REQ_STAMP_FILE}"
  # jieba 0.42.1 is pure-Python sdist-only on PyPI -> build platform-independent py3-none-any wheel
  "${PIP_BIN}" wheel --no-deps --wheel-dir "${WHEELS_CACHE_DIR}" "jieba==0.42.1"

  # Pin httpx & pdfplumber to audited .venv versions; expand uvicorn[standard] extras for Windows markers.
  # All direct runtime packages (including colorama) are sourced solely from backend/requirements.txt
  # via PEP 508 canonicalized package matching (no unanchored prefix filtering).
  REQ_WIN_TMP="${TMPDIR}/thesis-win-reqs.txt"
  "${PY_HOST}" "${WHEELS_HELPER}" gen-reqs \
    --requirements "${REPO_ROOT}/backend/requirements.txt" \
    --output "${REQ_WIN_TMP}"

  "${PIP_BIN}" download \
    --dest "${WHEELS_CACHE_DIR}" \
    --platform win_amd64 \
    --python-version 3.12 \
    --implementation cp \
    --abi cp312 --abi abi3 --abi none \
    --only-binary=:all: \
    -r "${REQ_WIN_TMP}"

  printf "%s\n" "${REQ_FINGERPRINT}" > "${REQ_STAMP_FILE}"
fi

echo "=== [4/7] Verifying Windows 3.12 dependency closure & self_check consistency ==="
"${PY_HOST}" "${WHEELS_HELPER}" verify \
  --wheels-dir "${WHEELS_CACHE_DIR}" \
  --requirements "${REPO_ROOT}/backend/requirements.txt" \
  --self-check "${PACKAGING_DIR}/scripts/self_check.py"

echo "=== [5/7] Assembling pure-ASCII staging directory (${STAGING_DIR}) ==="
rm -rf "${STAGING_DIR}"
mkdir -p \
  "${STAGING_DIR}/backend" \
  "${STAGING_DIR}/frontend" \
  "${STAGING_DIR}/python/Lib/site-packages" \
  "${STAGING_DIR}/wheels" \
  "${STAGING_DIR}/scripts" \
  "${STAGING_DIR}/launchers" \
  "${STAGING_DIR}/service" \
  "${STAGING_DIR}/docs"

# Backend source (excluding __pycache__ / *.pyc / tests / .venv / caches)
cp -r "${REPO_ROOT}/backend/app" "${STAGING_DIR}/backend/app"
cp -r "${REPO_ROOT}/backend/alembic" "${STAGING_DIR}/backend/alembic"
cp "${REPO_ROOT}/backend/alembic.ini" "${STAGING_DIR}/backend/alembic.ini"
cp "${REPO_ROOT}/backend/requirements.txt" "${STAGING_DIR}/backend/requirements.txt"
chmod -R u+w "${STAGING_DIR}/backend"
find "${STAGING_DIR}/backend" -type d -name "__pycache__" -exec rm -rf {} +
find "${STAGING_DIR}/backend" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete

# Prebuilt frontend dist
cp -r "${REPO_ROOT}/frontend/dist" "${STAGING_DIR}/frontend/dist"

# Root .env.example & README.md
cp "${REPO_ROOT}/.env.example" "${STAGING_DIR}/.env.example"
cp "${PACKAGING_DIR}/README-zh.md" "${STAGING_DIR}/README.md"

# Official Python 3.12.10 Embeddable + patched python312._pth + pre-extracted pip in Lib/site-packages
unzip -q "${PY_CACHE_DIR}/${PYTHON_ZIP_NAME}" -d "${STAGING_DIR}/python"
cat << 'EOF' > "${STAGING_DIR}/python/python312._pth"
python312.zip
.
Lib\site-packages
..\backend

# Uncomment to run site.main() automatically
import site
EOF
# Convert python312._pth to CRLF for Windows convention
"${PY_HOST}" -c '
from pathlib import Path
p = Path("'"${STAGING_DIR}/python/python312._pth"'")
p.write_bytes(p.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))
'

# Extract bundled pip wheel directly into python/Lib/site-packages so `python.exe -m pip` works 100% offline
PIP_WHL="$(find "${WHEELS_CACHE_DIR}" -maxdepth 1 -name 'pip-*.whl' | head -n 1)"
[[ -n "${PIP_WHL}" ]] || { echo "ERROR: pip wheel not found in ${WHEELS_CACHE_DIR}" >&2; exit 1; }
unzip -q "${PIP_WHL}" -d "${STAGING_DIR}/python/Lib/site-packages"

# Copy all verified wheels + generate manifest with SHA-256
cp "${WHEELS_CACHE_DIR}"/*.whl "${STAGING_DIR}/wheels/"
(cd "${STAGING_DIR}/wheels" && sha256sum *.whl > wheels-manifest.sha256)

# Copy WinSW service wrapper + config + MIT license
cp "${WINSW_CACHE_DIR}/${WINSW_BIN_NAME}" "${STAGING_DIR}/service/ThesisManagerService.exe"
cp "${PACKAGING_DIR}/service/ThesisManagerService.xml" "${STAGING_DIR}/service/ThesisManagerService.xml"
cp "${WINSW_CACHE_DIR}/LICENSE-WinSW.txt" "${STAGING_DIR}/service/LICENSE-WinSW.txt"

# Copy Python helper scripts (UTF-8 no BOM)
cp "${PACKAGING_DIR}/scripts/write_env.py" "${STAGING_DIR}/scripts/write_env.py"
cp "${PACKAGING_DIR}/scripts/self_check.py" "${STAGING_DIR}/scripts/self_check.py"

# Convert PowerShell scripts (.ps1) & plain-text Chinese guide (README-zh.txt) to UTF-8 with BOM + CRLF
# so Windows PowerShell 5.1 and Notepad render Chinese 100% cleanly on every locale.
# Convert .bat wrappers (pure ASCII) to CRLF.
"${PY_HOST}" - "${PACKAGING_DIR}" "${STAGING_DIR}" << 'PYEOF'
import sys
from pathlib import Path

pkg = Path(sys.argv[1])
stg = Path(sys.argv[2])

def write_utf8_bom_crlf(src: Path, dst: Path) -> None:
    text = src.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\n", "\r\n")
    dst.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))

def write_ascii_crlf(src: Path, dst: Path) -> None:
    text = src.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n", "\r\n")
    if not text.isascii():
        raise ValueError(f"Expected pure ASCII in .bat file: {src}")
    dst.write_bytes(text.encode("ascii"))

for ps1 in sorted((pkg / "scripts").glob("*.ps1")):
    write_utf8_bom_crlf(ps1, stg / "scripts" / ps1.name)

for bat in sorted((pkg / "scripts").glob("*.bat")):
    write_ascii_crlf(bat, stg / "scripts" / bat.name)

for bat in sorted((pkg / "launchers").glob("*.bat")):
    write_ascii_crlf(bat, stg / "launchers" / bat.name)

write_utf8_bom_crlf(pkg / "README-zh.md", stg / "docs" / "README-zh.txt")
print("Encoded all .ps1/.txt as UTF-8+BOM CRLF and all .bat as pure ASCII CRLF.")
PYEOF

echo "=== [6/7] Auditing staging tree for ZERO non-ASCII filenames (makensis 3.09 guard) ==="
"${PY_HOST}" - "${STAGING_DIR}" << 'PYEOF'
import os, sys
root = sys.argv[1]
bad = []
total_files = 0
for dp, dns, fns in os.walk(root):
    for name in dns + fns:
        if not name.isascii():
            bad.append(os.path.join(dp, name))
    total_files += len(fns)
if bad:
    print("ERROR: Non-ASCII entries found in staging directory (would crash makensis 3.09):", file=sys.stderr)
    for b in bad:
        print("  ", b, file=sys.stderr)
    sys.exit(1)
print(f"ASCII filename check PASSED ({total_files} staged files, 0 non-ASCII paths).")
PYEOF

echo "=== [7/7] Compiling NSIS installer (ASCII OutFile -> mv to final Chinese filename) ==="
rm -f "${OUT_ASCII}" "${OUT_FINAL}" "${OUT_FINAL}.sha256"
makensis \
  -INPUTCHARSET UTF8 \
  -V3 \
  -DPRODUCT_VERSION="${VERSION}" \
  -DSTAGING_DIR="${STAGING_DIR}" \
  -DOUTPUT_EXE="${OUT_ASCII}" \
  "${PACKAGING_DIR}/installer.nsi"

[[ -f "${OUT_ASCII}" ]] || { echo "ERROR: makensis did not produce ${OUT_ASCII}" >&2; exit 1; }
mv -f "${OUT_ASCII}" "${OUT_FINAL}"

SIZE_BYTES="$(stat -c%s "${OUT_FINAL}")"
SHA256_HEX="$(sha256sum "${OUT_FINAL}" | awk '{print $1}')"
printf "%s  %s\n" "${SHA256_HEX}" "$(basename "${OUT_FINAL}")" > "${OUT_FINAL}.sha256"

echo ""
echo "============================================================"
echo "BUILD SUCCESS!"
echo "  Installer : ${OUT_FINAL}"
echo "  Size      : ${SIZE_BYTES} bytes ($(numfmt --to=iec-i --suffix=B "${SIZE_BYTES}" 2>/dev/null || echo "${SIZE_BYTES} B"))"
echo "  SHA-256   : ${SHA256_HEX}"
echo "============================================================"
