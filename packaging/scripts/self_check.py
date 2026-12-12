"""Offline post-install runtime & dependency verification script for Thesis Manager.

Single source of truth: runtime third-party packages are derived directly from
`backend/requirements.txt` (no duplicated hardcoded package list).
Uses Python standard library only so it runs in Windows Embeddable Python.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import re
import sqlite3
import sys
from pathlib import Path

APP_MODULES: tuple[str, ...] = (
    "app.core.config",
    "app.main",
    "app.run",
)

# Only packages whose top-level import name differs from PEP 503 canonical name (`-` -> `_`).
PACKAGE_IMPORT_OVERRIDES: dict[str, str] = {
    "argon2-cffi": "argon2",
    "beautifulsoup4": "bs4",
    "pillow": "PIL",
    "python-docx": "docx",
    "python-multipart": "multipart",
}

_REQ_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


def canonicalize_pkg_name(name: str) -> str:
    """Normalize a distribution name per PEP 503."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def resolve_requirements_path(explicit: str | Path | None = None) -> Path:
    """Locate backend/requirements.txt in either installed layout or repository layout."""
    if explicit is not None:
        return Path(explicit).resolve()

    script_path = Path(__file__).resolve()
    candidates = (
        # Installed Windows layout: <INSTDIR>/scripts/self_check.py -> <INSTDIR>/backend/requirements.txt
        script_path.parent.parent / "backend" / "requirements.txt",
        # Repository layout: <REPO>/packaging/scripts/self_check.py -> <REPO>/backend/requirements.txt
        script_path.parents[2] / "backend" / "requirements.txt",
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    return candidates[0]


def parse_requirements(req_path: Path) -> list[str]:
    """Parse canonical distribution names from a requirements.txt file (single source of truth)."""
    if not req_path.is_file():
        raise FileNotFoundError(f"Requirements file not found: {req_path}")

    packages: list[str] = []
    seen: set[str] = set()
    for raw_line in req_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith(("-r", "--", "-e", "-c")):
            continue
        # Strip environment marker if present
        req_part = line.split(";", 1)[0].strip()
        # Strip extras and version specifiers
        m = _REQ_NAME_RE.match(req_part)
        if not m:
            raise ValueError(f"Unable to parse requirement line: {raw_line!r}")
        cname = canonicalize_pkg_name(m.group(1))
        if cname not in seen:
            seen.add(cname)
            packages.append(cname)
    return packages


def package_to_import_name(canonical_pkg: str) -> str:
    """Map a canonical package name to its top-level Python import module."""
    if canonical_pkg in PACKAGE_IMPORT_OVERRIDES:
        return PACKAGE_IMPORT_OVERRIDES[canonical_pkg]
    return canonical_pkg.replace("-", "_")


def derive_required_entries(req_path: Path) -> tuple[list[tuple[str, str]], tuple[str, ...]]:
    """Return ((canonical_pkg, import_module) list derived from requirements.txt, APP_MODULES)."""
    pkgs = parse_requirements(req_path)
    third_party = [(pkg, package_to_import_name(pkg)) for pkg in pkgs]
    return third_party, APP_MODULES


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Thesis Manager offline runtime self-check")
    parser.add_argument(
        "--requirements",
        default=None,
        help="Optional explicit path to backend/requirements.txt",
    )
    args = parser.parse_args(argv)

    req_path = resolve_requirements_path(args.requirements)
    try:
        third_party, app_modules = derive_required_entries(req_path)
    except Exception as exc:
        print(f"RUNTIME_SELF_CHECK_FAILED: cannot load requirements ({exc})", file=sys.stderr)
        return 1

    if not third_party:
        print(
            f"RUNTIME_SELF_CHECK_FAILED: no requirements parsed from {req_path}",
            file=sys.stderr,
        )
        return 1

    missing: list[str] = []
    for pkg_name, mod_name in third_party:
        try:
            importlib.metadata.distribution(pkg_name)
        except importlib.metadata.PackageNotFoundError as exc:
            missing.append(f"dist:{pkg_name}: {exc}")
        try:
            importlib.import_module(mod_name)
        except Exception as exc:
            missing.append(f"import:{mod_name} (from {pkg_name}): {exc}")

    for mod_name in app_modules:
        try:
            importlib.import_module(mod_name)
        except Exception as exc:
            missing.append(f"app:{mod_name}: {exc}")

    if missing:
        print("RUNTIME_SELF_CHECK_FAILED:", file=sys.stderr)
        for item in missing:
            print(f"  - {item}", file=sys.stderr)
        return 1

    # Verify SQLite FTS5 support in bundled sqlite3.dll
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE _fts5_chk USING fts5(content);")
    finally:
        conn.close()

    print(
        f"RUNTIME_SELF_CHECK_OK python={sys.version.split()[0]} "
        f"sqlite={sqlite3.sqlite_version} packages={len(third_party)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
