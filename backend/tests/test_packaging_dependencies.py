"""Regression tests ensuring single-source dependency consistency across requirements, self_check, and build."""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS_FILE = REPO_ROOT / "backend" / "requirements.txt"
SELF_CHECK_FILE = REPO_ROOT / "packaging" / "scripts" / "self_check.py"
WIN_WHEELS_HELPER_FILE = REPO_ROOT / "packaging" / "scripts" / "win_wheels_helper.py"
BUILD_INSTALLER_FILE = REPO_ROOT / "packaging" / "build_installer.sh"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_self_check_module():
    return _load_module("thesis_packaging_self_check", SELF_CHECK_FILE)


def _load_win_wheels_helper_module():
    return _load_module("thesis_packaging_win_wheels_helper", WIN_WHEELS_HELPER_FILE)


def _create_fake_wheel(
    wheels_dir: Path,
    dist_name: str,
    version: str,
    requires_dist: list[str] | None = None,
) -> Path:
    norm_file = dist_name.replace("-", "_")
    whl_path = wheels_dir / f"{norm_file}-{version}-py3-none-any.whl"
    meta_lines = [
        "Metadata-Version: 2.1",
        f"Name: {dist_name}",
        f"Version: {version}",
    ]
    for dep in requires_dist or []:
        meta_lines.append(f"Requires-Dist: {dep}")
    meta_content = "\n".join(meta_lines) + "\n"
    dist_info = f"{norm_file}-{version}.dist-info"
    with zipfile.ZipFile(whl_path, "w") as zf:
        zf.writestr(f"{dist_info}/METADATA", meta_content)
        zf.writestr(f"{dist_info}/WHEEL", "Wheel-Version: 1.0\nTag: py3-none-any\n")
        zf.writestr(f"{dist_info}/RECORD", "")
    return whl_path


def _parse_requirements_pep508(path: Path) -> list[Requirement]:
    reqs: list[Requirement] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        reqs.append(Requirement(line))
    return reqs


def test_requirements_txt_contains_colorama_and_has_no_duplicates():
    reqs = _parse_requirements_pep508(REQUIREMENTS_FILE)
    names = [canonicalize_name(r.name) for r in reqs]
    assert len(names) == len(set(names)), f"Duplicate entries in requirements.txt: {names}"
    assert "colorama" in names, "colorama must be declared in backend/requirements.txt"


def test_self_check_derives_packages_solely_from_requirements_txt():
    sc = _load_self_check_module()
    resolved = sc.resolve_requirements_path()
    assert resolved == REQUIREMENTS_FILE.resolve()

    expected_pkgs = {canonicalize_name(r.name) for r in _parse_requirements_pep508(REQUIREMENTS_FILE)}
    derived_entries, app_modules = sc.derive_required_entries(REQUIREMENTS_FILE)
    derived_pkgs = {canonicalize_name(pkg) for pkg, _ in derived_entries}

    assert derived_pkgs == expected_pkgs, (
        f"self_check packages drifted from backend/requirements.txt: "
        f"only_in_self_check={sorted(derived_pkgs - expected_pkgs)}, "
        f"only_in_requirements={sorted(expected_pkgs - derived_pkgs)}"
    )
    assert set(sc.PACKAGE_IMPORT_OVERRIDES.keys()).issubset(expected_pkgs), (
        "Stale entries found in PACKAGE_IMPORT_OVERRIDES that are not in backend/requirements.txt"
    )
    assert "app.main" in app_modules
    assert "app.run" in app_modules


def test_self_check_script_passes_live_in_backend_runtime():
    env = os.environ.copy()
    backend_dir = str(REPO_ROOT / "backend")
    env["PYTHONPATH"] = (
        f"{backend_dir}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else backend_dir
    )
    proc = subprocess.run(
        [sys.executable, str(SELF_CHECK_FILE), "--requirements", str(REQUIREMENTS_FILE)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"self_check.py failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert "RUNTIME_SELF_CHECK_OK" in proc.stdout


def test_self_check_fails_if_requirements_declares_missing_package(tmp_path: Path):
    fake_req = tmp_path / "requirements.txt"
    fake_req.write_text("nonexistent-thesis-guard-pkg>=1.0.0\n", encoding="utf-8")

    env = os.environ.copy()
    backend_dir = str(REPO_ROOT / "backend")
    env["PYTHONPATH"] = (
        f"{backend_dir}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else backend_dir
    )
    proc = subprocess.run(
        [sys.executable, str(SELF_CHECK_FILE), "--requirements", str(fake_req)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode != 0
    assert "nonexistent-thesis-guard-pkg" in proc.stderr


def test_build_installer_uses_requirements_as_single_source_for_colorama():
    script_text = BUILD_INSTALLER_FILE.read_text(encoding="utf-8")
    helper_text = WIN_WHEELS_HELPER_FILE.read_text(encoding="utf-8")
    # Must not independently inject colorama outside backend/requirements.txt
    assert not re.search(r"^\s*colorama\b", script_text, flags=re.MULTILINE), (
        "build_installer.sh must source colorama from backend/requirements.txt, not hardcode it"
    )
    assert not re.search(r"['\"]colorama\b", helper_text), (
        "win_wheels_helper.py must source colorama from backend/requirements.txt, not hardcode it"
    )
    assert "backend/requirements.txt" in script_text
    assert "self_check.py" in script_text
    assert "win_wheels_helper.py" in script_text
    assert "derive_required_entries" in helper_text

    # M-05: must NOT rely on hardcoded wheel count threshold (e.g. -lt 48) or unanchored grep -vE
    assert not re.search(r"-lt\s+\d+", script_text), (
        "build_installer.sh must not gate wheel cache refresh on a hardcoded wheel count"
    )
    assert "grep -vE" not in script_text, (
        "build_installer.sh must not use unanchored grep -vE to filter requirement names"
    )
    assert ".reqs.sha256" in script_text

    # Syntax check on Linux/POSIX shells
    proc = subprocess.run(
        ["bash", "-n", str(BUILD_INSTALLER_FILE)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"bash -n failed: {proc.stderr}"


def test_win_wheels_helper_pep508_boundary_preserves_prefix_lookalikes(tmp_path: Path):
    helper = _load_win_wheels_helper_module()
    req_file = tmp_path / "requirements.txt"
    req_file.write_text(
        "\n".join(
            [
                "# Direct deps + lookalike prefix names",
                "colorama>=0.4.6,<1.0.0",
                "httpx>=0.27.2,<1.0.0",
                "httpx-ws>=0.7.0",
                "Httpx-SSE>=0.4.0",
                "uvicorn[standard]>=0.32.0,<1.0.0",
                "uvicorn-worker>=0.3.0",
                "jieba>=0.42.1,<1.0.0",
                "jieba-fast>=0.53",
                "pdfplumber>=0.11.4,<1.0.0",
                "pdfplumber-extra>=0.1.0",
                "citeproc-py>=0.8.2",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    generated = helper.generate_windows_requirements(req_file)
    gen_lines = [ln.strip() for ln in generated.splitlines() if ln.strip()]
    gen_names = [canonicalize_name(Requirement(ln).name) for ln in gen_lines]

    # Prefix lookalikes MUST NOT be accidentally stripped
    for must_keep in ("colorama", "httpx-ws", "httpx-sse", "uvicorn-worker", "jieba-fast", "pdfplumber-extra", "citeproc-py"):
        assert must_keep in gen_names, f"Expected {must_keep} to be preserved in {gen_lines}"

    # Exact overridden packages appear only via explicit Windows pins (and jieba is built separately)
    assert "jieba" not in gen_names
    assert gen_names.count("httpx") == 1
    assert "httpx==0.28.1" in gen_lines
    assert gen_names.count("pdfplumber") == 1
    assert "pdfplumber==0.11.10" in gen_lines
    assert gen_names.count("uvicorn") == 1
    assert "pip" in gen_names


def test_win_wheels_helper_cache_invalidation_without_magic_number(tmp_path: Path):
    helper = _load_win_wheels_helper_module()
    wheels_dir = tmp_path / "wheels_win"
    wheels_dir.mkdir()
    req_file = tmp_path / "requirements.txt"
    req_file.write_text("alpha-pkg>=1.0.0\n", encoding="utf-8")

    # Only 3 wheels (nowhere near 48) -> must pass when dependency closure is satisfied
    _create_fake_wheel(
        wheels_dir,
        "alpha-pkg",
        "1.2.0",
        requires_dist=['beta-dep>=0.5.0; sys_platform == "win32"'],
    )
    _create_fake_wheel(wheels_dir, "beta-dep", "0.6.0")
    _create_fake_wheel(wheels_dir, "pip", "25.0")

    valid, reason = helper.is_wheel_cache_valid(wheels_dir, req_file, SELF_CHECK_FILE)
    assert valid, f"Expected valid 3-wheel closure without magic count, got: {reason}"

    # Write matching fingerprint stamp -> still valid
    fp_initial = helper.compute_requirements_fingerprint(req_file)
    stamp = wheels_dir / helper.FINGERPRINT_FILENAME
    stamp.write_text(fp_initial + "\n", encoding="utf-8")
    valid, reason = helper.is_wheel_cache_valid(wheels_dir, req_file, SELF_CHECK_FILE)
    assert valid, reason

    # 1) Updating version constraint invalidates cache via SHA-256 fingerprint mismatch
    req_file.write_text("alpha-pkg>=1.0.0,<2.0.0\n", encoding="utf-8")
    fp_updated = helper.compute_requirements_fingerprint(req_file)
    assert fp_updated != fp_initial
    valid, reason = helper.is_wheel_cache_valid(wheels_dir, req_file, SELF_CHECK_FILE)
    assert not valid and "fingerprint changed" in reason.lower()

    # 2) Adding a new requirement invalidates cache even when stamp is absent
    stamp.unlink()
    req_file.write_text("alpha-pkg>=1.0.0\ngamma-new>=2.0.0\n", encoding="utf-8")
    valid, reason = helper.is_wheel_cache_valid(wheels_dir, req_file, SELF_CHECK_FILE)
    assert not valid and "gamma-new" in reason

    # 3) Missing Windows transitive dependency invalidates cache
    req_file.write_text("alpha-pkg>=1.0.0\n", encoding="utf-8")
    (wheels_dir / "beta_dep-0.6.0-py3-none-any.whl").unlink()
    valid, reason = helper.is_wheel_cache_valid(wheels_dir, req_file, SELF_CHECK_FILE)
    assert not valid and "beta-dep" in reason

    # 4) Duplicate wheels for the same package are rejected
    _create_fake_wheel(wheels_dir, "beta-dep", "0.6.0")
    _create_fake_wheel(wheels_dir, "alpha-pkg", "1.3.0")
    ok, errors, _ = helper.verify_wheel_closure(wheels_dir, req_file, SELF_CHECK_FILE)
    assert not ok and any("Duplicate wheel" in e for e in errors)

    # 5) Extras declared in requirements.txt are enforced dynamically (no hardcoded extra list)
    (wheels_dir / "alpha_pkg-1.3.0-py3-none-any.whl").unlink()
    _create_fake_wheel(
        wheels_dir,
        "alpha-pkg",
        "1.2.0",
        requires_dist=[
            'beta-dep>=0.5.0; sys_platform == "win32"',
            'extra-dep>=1.0.0; extra == "fast"',
        ],
    )
    req_file.write_text("alpha-pkg[fast]>=1.0.0\n", encoding="utf-8")
    ok, errors, _ = helper.verify_wheel_closure(wheels_dir, req_file, SELF_CHECK_FILE)
    assert not ok and any("extra-dep" in e for e in errors)
    _create_fake_wheel(wheels_dir, "extra-dep", "1.1.0")
    ok, errors, _ = helper.verify_wheel_closure(wheels_dir, req_file, SELF_CHECK_FILE)
    assert ok, errors


def test_win_wheels_helper_cli_subcommands(tmp_path: Path):
    wheels_dir = tmp_path / "wheels"
    wheels_dir.mkdir()
    req_file = tmp_path / "requirements.txt"
    out_req = tmp_path / "win-reqs.txt"
    req_file.write_text("sample-lib>=1.0.0\n", encoding="utf-8")
    _create_fake_wheel(wheels_dir, "sample-lib", "1.0.0")
    _create_fake_wheel(wheels_dir, "pip", "25.0")

    fp_proc = subprocess.run(
        [sys.executable, str(WIN_WHEELS_HELPER_FILE), "fingerprint", "--requirements", str(req_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert fp_proc.returncode == 0
    assert len(fp_proc.stdout.strip()) == 64

    gen_proc = subprocess.run(
        [
            sys.executable,
            str(WIN_WHEELS_HELPER_FILE),
            "gen-reqs",
            "--requirements",
            str(req_file),
            "--output",
            str(out_req),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert gen_proc.returncode == 0
    assert "sample-lib>=1.0.0" in out_req.read_text(encoding="utf-8")

    chk_proc = subprocess.run(
        [
            sys.executable,
            str(WIN_WHEELS_HELPER_FILE),
            "check-cache",
            "--wheels-dir",
            str(wheels_dir),
            "--requirements",
            str(req_file),
            "--self-check",
            str(SELF_CHECK_FILE),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk_proc.returncode == 0, chk_proc.stderr

    ver_proc = subprocess.run(
        [
            sys.executable,
            str(WIN_WHEELS_HELPER_FILE),
            "verify",
            "--wheels-dir",
            str(wheels_dir),
            "--requirements",
            str(req_file),
            "--self-check",
            str(SELF_CHECK_FILE),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ver_proc.returncode == 0, ver_proc.stderr
    assert "Verified 2 wheels" in ver_proc.stdout
