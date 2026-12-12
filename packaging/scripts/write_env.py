"""Generate default .env in UTF-8 (without BOM) on first installation without overwriting existing config."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> int:
    install_dir_raw = os.environ.get("TM_INSTALL_DIR", "").strip()
    data_dir_raw = os.environ.get("TM_DATA_DIR", "").strip()
    if not install_dir_raw or not data_dir_raw:
        print("ERROR: TM_INSTALL_DIR and TM_DATA_DIR must be set.", file=sys.stderr)
        return 1

    install_dir = Path(install_dir_raw).resolve()
    data_dir = Path(data_dir_raw).resolve()

    # Ensure separated data directory layout exists
    for sub in ("", "blobs", "config", "logs", "tmp", "backups"):
        target = data_dir / sub if sub else data_dir
        target.mkdir(parents=True, exist_ok=True)

    # Also ensure service logs directory inside install dir if writable
    (install_dir / "logs" / "service").mkdir(parents=True, exist_ok=True)

    env_path = install_dir / ".env"
    if env_path.exists():
        print(f"Existing .env preserved at {env_path}")
        return 0

    # Escape backslashes? No: python-dotenv reads unquoted Windows paths verbatim (e.g. C:\Users\...)
    # Strip any accidental newlines for safety.
    safe_data_dir = str(data_dir).replace("\r", "").replace("\n", "")
    content = (
        "# Thesis Manager Production Configuration (auto-generated on install)\n"
        "# Security: NEVER bind 0.0.0.0; keep THESIS_HOST=127.0.0.1 and use `tailscale serve` for remote HTTPS.\n"
        "THESIS_ENV=production\n"
        "THESIS_HOST=127.0.0.1\n"
        "THESIS_PORT=8765\n"
        f"THESIS_DATA_DIR={safe_data_dir}\n"
        "THESIS_SECRET_KEY=\n"
        "THESIS_ALLOWED_ORIGINS=http://127.0.0.1:8765,http://localhost:8765\n"
        "THESIS_TRUST_PROXY_HEADERS=false\n"
        "THESIS_COOKIE_SECURE=false\n"
        "THESIS_SESSION_TTL_HOURS=168\n"
        "THESIS_STRICT_OFFLINE_MODE=false\n"
        "THESIS_MAX_DOCUMENT_BYTES=209715200\n"
        "THESIS_MAX_VIDEO_BYTES=2147483648\n"
        "THESIS_MAX_DOCX_UNCOMPRESSED_BYTES=104857600\n"
        "THESIS_MAX_DOCX_COMPRESSION_RATIO=100.0\n"
        "THESIS_MAX_DOCX_ZIP_ENTRIES=2000\n"
        "THESIS_TASK_WORKERS=4\n"
    )
    # Write UTF-8 WITHOUT BOM so the first key (THESIS_ENV) is always parsed cleanly by python-dotenv
    env_path.write_text(content, encoding="utf-8", newline="\n")
    print(f"Generated default UTF-8 .env at {env_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
