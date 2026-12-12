"""Windows 3.12 offline wheel cache & single-source requirements helper for build_installer.sh.

Eliminates hardcoded wheel-count magic numbers and unanchored regex filtering:
- Parses backend/requirements.txt strictly via PEP 508/503 (`packaging.requirements`).
- Excludes only exact canonicalized package names when applying Windows overrides/extras.
- Computes deterministic SHA-256 fingerprints for cache invalidation.
- Verifies 100% Windows 3.12 dependency closure and self_check.py single-source consistency.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import sys
import zipfile
from email.parser import Parser
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

# Packages built separately (sdist-only jieba) or pinned/expanded explicitly for win_amd64 markers.
WIN_OVERRIDE_EXCLUDED: frozenset[str] = frozenset({"jieba", "uvicorn", "httpx", "pdfplumber"})

JIEBA_WHEEL_SPEC = "jieba==0.42.1"

WIN_OVERRIDE_AND_EXTRA_SPECS: tuple[str, ...] = (
    "httpx==0.28.1",
    "pdfplumber==0.11.10",
    "uvicorn>=0.32.0,<1.0.0",
    "httptools>=0.6.3",
    "python-dotenv>=0.13",
    "PyYAML>=5.1",
    "watchfiles>=0.13",
    "websockets>=10.4",
    "pip>=24.0",
)

WIN_ENV: dict[str, str] = {
    "os_name": "nt",
    "sys_platform": "win32",
    "platform_machine": "AMD64",
    "platform_python_implementation": "CPython",
    "platform_release": "11",
    "platform_system": "Windows",
    "platform_version": "10.0.22631",
    "python_version": "3.12",
    "python_full_version": "3.12.10",
    "implementation_name": "cpython",
    "implementation_version": "3.12.10",
}

FINGERPRINT_FILENAME = ".reqs.sha256"


def parse_requirements_lines(req_file: Path) -> list[tuple[str, Requirement]]:
    """Parse non-empty, non-comment PEP 508 requirement lines from backend/requirements.txt."""
    parsed: list[tuple[str, Requirement]] = []
    for raw in req_file.read_text(encoding="utf-8-sig").splitlines():
        cleaned = raw.split("#", 1)[0].strip()
        if not cleaned:
            continue
        parsed.append((cleaned, Requirement(cleaned)))
    return parsed


def generate_windows_requirements(req_file: Path) -> str:
    """Generate pip download requirements for win_amd64 from backend/requirements.txt.

    Uses exact PEP 503 canonicalized package names so packages like `httpx-ws` or
    `uvicorn-worker` are never accidentally stripped by prefix matching.
    """
    lines: list[str] = []
    for cleaned, req in parse_requirements_lines(req_file):
        if canonicalize_name(req.name) in WIN_OVERRIDE_EXCLUDED:
            continue
        lines.append(cleaned)
    lines.extend(WIN_OVERRIDE_AND_EXTRA_SPECS)
    return "\n".join(lines) + "\n"


def compute_requirements_fingerprint(req_file: Path) -> str:
    """Compute a deterministic SHA-256 fingerprint covering requirements.txt and Windows specs."""
    normalized_reqs = "\n".join(cleaned for cleaned, _ in parse_requirements_lines(req_file))
    win_reqs = generate_windows_requirements(req_file)
    payload = (
        f"v1\n"
        f"[requirements]\n{normalized_reqs}\n"
        f"[jieba]\n{JIEBA_WHEEL_SPEC}\n"
        f"[win_reqs]\n{win_reqs}"
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify_wheel_closure(
    wheels_dir: Path,
    req_file: Path,
    self_check_file: Path,
) -> tuple[bool, list[str], int]:
    """Verify full Windows 3.12 dependency closure & self_check.py single-source consistency."""
    installed: dict[str, tuple[Version, str]] = {}
    reqs_by_pkg: dict[str, list[str]] = {}
    errors: list[str] = []

    wheel_files = sorted(wheels_dir.glob("*.whl")) if wheels_dir.is_dir() else []
    if not wheel_files:
        return False, ["No .whl files found in cache directory"], 0

    for whl in wheel_files:
        try:
            with zipfile.ZipFile(whl) as zf:
                meta_names = [n for n in zf.namelist() if n.endswith(".dist-info/METADATA")]
                if not meta_names:
                    errors.append(f"Wheel missing dist-info/METADATA: {whl.name}")
                    continue
                meta = Parser().parsestr(zf.read(meta_names[0]).decode("utf-8"))
        except (zipfile.BadZipFile, OSError, UnicodeDecodeError) as exc:
            errors.append(f"Corrupted wheel {whl.name}: {exc}")
            continue

        raw_name = meta.get("Name")
        raw_version = meta.get("Version")
        if not raw_name or not raw_version:
            errors.append(f"Wheel METADATA missing Name/Version: {whl.name}")
            continue
        cname = canonicalize_name(raw_name)
        ver = Version(raw_version)
        if cname in installed:
            errors.append(
                f"Duplicate wheel for package {cname}: {installed[cname][1]} and {whl.name}"
            )
            continue
        installed[cname] = (ver, whl.name)
        reqs_by_pkg[cname] = meta.get_all("Requires-Dist") or []

    parsed_reqs = parse_requirements_lines(req_file)
    extras_requested: dict[str, set[str]] = {}
    for _, req in parsed_reqs:
        cname = canonicalize_name(req.name)
        if req.extras:
            extras_requested.setdefault(cname, set()).update(req.extras)
        if cname not in installed:
            errors.append(f"Missing direct requirement: {req}")
        elif not req.specifier.contains(installed[cname][0], prereleases=True):
            errors.append(f"Version mismatch for {req}: got {installed[cname][0]}")

    for pkg, rlist in sorted(reqs_by_pkg.items()):
        req_extras = extras_requested.get(pkg, set())
        for raw in rlist:
            r = Requirement(raw)
            needed = (
                r.marker is None
                or r.marker.evaluate({**WIN_ENV, "extra": ""})
                or any(r.marker.evaluate({**WIN_ENV, "extra": ex}) for ex in req_extras)
            )
            if not needed:
                continue
            dep = canonicalize_name(r.name)
            if dep not in installed:
                errors.append(f"Missing Windows transitive dep: {pkg} -> {r}")
            elif not r.specifier.contains(installed[dep][0], prereleases=True):
                errors.append(
                    f"Transitive version mismatch: {pkg} -> {r} (got {installed[dep][0]})"
                )

    if "pip" not in installed:
        errors.append("Missing bundled pip wheel!")

    # Cross-check single-source consistency with packaging/scripts/self_check.py
    spec = importlib.util.spec_from_file_location("thesis_self_check", self_check_file)
    if spec is None or spec.loader is None:
        errors.append(f"Unable to load self_check module from {self_check_file}")
    else:
        sc_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sc_mod)
        sc_entries, _ = sc_mod.derive_required_entries(req_file)
        req_names = {canonicalize_name(req.name) for _, req in parsed_reqs}
        sc_names = {canonicalize_name(pkg) for pkg, _ in sc_entries}
        if sc_names != req_names:
            errors.append(
                f"self_check/requirements mismatch: sc={sorted(sc_names)} vs req={sorted(req_names)}"
            )
        for pkg in sorted(sc_names):
            if pkg not in installed:
                errors.append(f"self_check package missing from cached wheels: {pkg}")

    return len(errors) == 0, errors, len(installed)


def is_wheel_cache_valid(
    wheels_dir: Path,
    req_file: Path,
    self_check_file: Path,
) -> tuple[bool, str]:
    """Determine whether the cached win_amd64 wheels are valid without any hardcoded wheel count.

    Rules:
    - If `.reqs.sha256` exists, it MUST match the current requirements fingerprint.
    - Regardless of stamp presence, the cached wheels MUST pass full Windows 3.12 closure
      and `self_check.py` single-source verification.
    """
    expected_fp = compute_requirements_fingerprint(req_file)
    stamp_file = wheels_dir / FINGERPRINT_FILENAME
    if stamp_file.is_file():
        actual_fp = stamp_file.read_text(encoding="utf-8").strip()
        if actual_fp != expected_fp:
            return (
                False,
                f"Requirements fingerprint changed (cached={actual_fp[:12]} != current={expected_fp[:12]})",
            )

    ok, errors, count = verify_wheel_closure(wheels_dir, req_file, self_check_file)
    if not ok:
        return False, "; ".join(errors[:5])
    return True, f"Valid wheel cache ({count} wheels, fp={expected_fp[:12]})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Windows wheel cache helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("gen-reqs", help="Generate Windows pip download requirements file")
    p_gen.add_argument("--requirements", required=True, type=Path)
    p_gen.add_argument("--output", required=True, type=Path)

    p_fp = sub.add_parser("fingerprint", help="Print SHA-256 fingerprint of requirements")
    p_fp.add_argument("--requirements", required=True, type=Path)

    p_chk = sub.add_parser("check-cache", help="Exit 0 if wheel cache is up-to-date and valid")
    p_chk.add_argument("--wheels-dir", required=True, type=Path)
    p_chk.add_argument("--requirements", required=True, type=Path)
    p_chk.add_argument("--self-check", required=True, type=Path)

    p_ver = sub.add_parser("verify", help="Verify Windows 3.12 dependency closure & self_check")
    p_ver.add_argument("--wheels-dir", required=True, type=Path)
    p_ver.add_argument("--requirements", required=True, type=Path)
    p_ver.add_argument("--self-check", required=True, type=Path)

    args = parser.parse_args(argv)

    if args.cmd == "gen-reqs":
        args.output.write_text(
            generate_windows_requirements(args.requirements), encoding="utf-8"
        )
        return 0

    if args.cmd == "fingerprint":
        print(compute_requirements_fingerprint(args.requirements))
        return 0

    if args.cmd == "check-cache":
        valid, reason = is_wheel_cache_valid(
            args.wheels_dir, args.requirements, args.self_check
        )
        print(reason)
        return 0 if valid else 1

    if args.cmd == "verify":
        ok, errors, count = verify_wheel_closure(
            args.wheels_dir, args.requirements, args.self_check
        )
        if not ok:
            for e in errors:
                print("ERROR:", e, file=sys.stderr)
            return 1
        print(f"Verified {count} wheels: 100% Windows 3.12 dependency closure satisfied.")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
