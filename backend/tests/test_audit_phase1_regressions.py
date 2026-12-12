"""Regression tests covering all Phase 1 audit findings (High-01~02, Medium-01~05, Low-01~03)."""

from __future__ import annotations

import hashlib
import io
import os
import socket
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import docx
import httpx
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import create_engine
from starlette.requests import Request

from app.api import literature as lit_api
from app.core.audit import sanitize_detail
from app.core.config import Settings
from app.core.deps import _validate_origin_and_csrf
from app.core.exceptions import AppError
from app.main import create_app
from app.models.entities import AsyncTask, Base
from app.schemas.literature import BibliographyImportRequest
from app.services.tasks import TaskManager
from tests.conftest import STRONG_PASSWORD, make_jpeg_with_exif, make_sample_pdf

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _wait_task(client: TestClient, task_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/api/v1/tasks/{task_id}")
        assert r.status_code == 200
        body = r.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"Task {task_id} did not finish within {timeout}s")


def _make_docx_missing_rels() -> bytes:
    """Malformed .docx with [Content_Types].xml and word/document.xml but missing _rels/.rels."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Broken OOXML</w:t></w:r></w:p></w:body></w:document>",
        )
    return buf.getvalue()


def _make_docx_broken_office_rel() -> bytes:
    """Malformed .docx WITH _rels/.rels but missing officeDocument relationship (triggers python-docx KeyError)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>',
        )
    return buf.getvalue()


# ---------------------------------------------------------------------------
# High-01: X-Forwarded-For spoofing cannot bypass login rate limit or spoof audit client_ip
# ---------------------------------------------------------------------------


def test_high01_rotating_xff_and_usernames_triggers_429_default_mode(app_instance):
    with TestClient(app_instance) as c:
        r_setup = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        )
        assert r_setup.status_code == 201

    # Rotating X-Forwarded-For + rotating usernames MUST hit 429 RATE_LIMITED
    with TestClient(app_instance) as attacker:
        statuses: list[int] = []
        for idx in range(12):
            res = attacker.post(
                "/api/v1/auth/login",
                json={"username": f"enum_user_{idx}", "password": "WrongPassword!123"},
                headers={"X-Forwarded-For": f"198.51.100.{idx + 1}"},
            )
            statuses.append(res.status_code)
            if res.status_code == 429:
                assert res.json()["error"]["code"] == "RATE_LIMITED"
                assert int(res.headers.get("Retry-After", "0")) >= 1
                break
        assert 401 in statuses
        assert 429 in statuses, f"Expected 429 when rotating XFF, got {statuses}"


def test_high01_trusted_proxy_uses_rightmost_valid_ip_and_peer_rate_limit(tmp_path: Path):
    proxy_settings = Settings(
        env="test",
        host="127.0.0.1",
        port=8765,
        data_dir=tmp_path / "proxy_data",
        trust_proxy_headers=True,
        task_workers=1,
    )
    app = create_app(proxy_settings)
    with TestClient(app) as c:
        r_setup = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        )
        assert r_setup.status_code == 201

        # 1. Proxied login with attacker-prepended "127.0.0.1" + real Tailscale rightmost hop "100.99.88.77"
        with TestClient(app) as remote:
            r_login = remote.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": STRONG_PASSWORD},
                headers={"X-Forwarded-For": "127.0.0.1, 100.99.88.77"},
            )
            assert r_login.status_code == 200

            # 2. Invalid rightmost IP string must fall back to socket peer, never store garbage
            r_login_bad_ip = remote.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": STRONG_PASSWORD},
                headers={"X-Forwarded-For": "127.0.0.1, not_an_ip_addr"},
            )
            assert r_login_bad_ip.status_code == 200

        logs = c.get("/api/v1/audit-logs", params={"action": "auth.login", "limit": 10}).json()["items"]
        ips = [entry["client_ip"] for entry in logs]
        assert "100.99.88.77" in ips, f"Expected rightmost Tailscale IP in audit logs, got {ips}"
        assert "not_an_ip_addr" not in ips
        assert "127.0.0.1" not in ips  # attacker-prepended first hop must NEVER win

    # 3. Multi-header X-Forwarded-For smuggling: rightmost header MUST win over first header
    from app.core.deps import get_client_ip

    multi_xff_scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "client": ("127.0.0.1", 51234),
        "headers": [
            (b"x-forwarded-for", b"127.0.0.1"),
            (b"x-forwarded-for", b"100.77.66.55"),
        ],
    }
    assert get_client_ip(Request(multi_xff_scope), proxy_settings) == "100.77.66.55"

    # 4. Even with trust_proxy_headers=True, rotating XFF MUST still trigger 429 via peer/global rate limit
    with TestClient(app) as attacker:
        statuses = []
        for idx in range(12):
            res = attacker.post(
                "/api/v1/auth/login",
                json={"username": f"probe_{idx}", "password": "WrongPassword!123"},
                headers={"X-Forwarded-For": f"198.51.100.{idx + 10}"},
            )
            statuses.append(res.status_code)
            if res.status_code == 429:
                break
        assert 429 in statuses, f"Expected 429 under trusted proxy mode with rotating XFF, got {statuses}"


# ---------------------------------------------------------------------------
# High-02: Alembic upgrade head on fresh DB (with FTS5) AND existing DB (both app & legacy)
# ---------------------------------------------------------------------------


def _run_alembic(data_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    alembic_exe = Path(sys.executable).parent / "alembic"
    env = os.environ.copy()
    env["THESIS_DATA_DIR"] = str(data_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [str(alembic_exe), *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _sqlite_tables(db_path: Path) -> set[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        return {r[0] for r in rows}
    finally:
        conn.close()


def test_high02_alembic_upgrade_head_fresh_db_and_fts5_search_and_downgrade(tmp_path: Path):
    fresh_dir = tmp_path / "alembic_fresh"
    res = _run_alembic(fresh_dir, "upgrade", "head")
    assert res.returncode == 0, f"alembic upgrade head failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}"

    db_path = fresh_dir / "thesis_manager.db"
    assert db_path.is_file()
    tables = _sqlite_tables(db_path)
    assert "alembic_version" in tables
    assert "async_tasks" in tables
    assert "literature" in tables
    assert "literature_fts_jieba" in tables
    assert "literature_fts_trigram" in tables

    # Boot app against Alembic-created DB and verify Chinese FTS5 search works end-to-end
    cfg = Settings(env="test", host="127.0.0.1", port=8765, data_dir=fresh_dir, task_workers=1)
    app = create_app(cfg)
    with TestClient(app) as c:
        setup = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        )
        assert setup.status_code == 201
        hdrs = {"X-CSRF-Token": setup.json()["csrf_token"], "Origin": "http://127.0.0.1:8765"}
        r_lit = c.post(
            "/api/v1/literature",
            json={"title": "临江市临江区数字部门涉企治理研究", "abstract": "优化营商环境实证分析"},
            headers=hdrs,
        )
        assert r_lit.status_code == 201
        r_search = c.get("/api/v1/search", params={"q": "临江"})
        assert r_search.status_code == 200
        assert r_search.json()["total"] == 1

    # Verify downgrade base -> upgrade head round-trip cleanly removes and recreates FTS5 tables
    res_down = _run_alembic(fresh_dir, "downgrade", "base")
    assert res_down.returncode == 0, res_down.stderr
    tables_after_down = _sqlite_tables(db_path)
    assert "literature_fts_jieba" not in tables_after_down
    assert "literature_fts_trigram" not in tables_after_down
    assert "literature" not in tables_after_down

    res_up2 = _run_alembic(fresh_dir, "upgrade", "head")
    assert res_up2.returncode == 0, res_up2.stderr
    tables_after_up2 = _sqlite_tables(db_path)
    assert "literature_fts_jieba" in tables_after_up2
    assert "literature_fts_trigram" in tables_after_up2


def test_high02_alembic_upgrade_head_on_existing_app_db_and_legacy_unversioned_db(tmp_path: Path):
    # Path A: DB initialized by create_app() -> CLI `alembic upgrade head` must succeed idempotently
    app_dir = tmp_path / "app_initialized"
    cfg = Settings(env="test", host="127.0.0.1", port=8765, data_dir=app_dir, task_workers=1)
    app = create_app(cfg)
    with TestClient(app) as c:
        assert c.get("/api/v1/auth/setup-status").status_code == 200

    res_existing = _run_alembic(app_dir, "upgrade", "head")
    assert res_existing.returncode == 0, f"alembic upgrade head crashed on app DB:\n{res_existing.stderr}"
    tables_a = _sqlite_tables(app_dir / "thesis_manager.db")
    assert {"alembic_version", "literature_fts_jieba", "literature_fts_trigram"}.issubset(tables_a)

    # Path B: Pre-fix legacy DB created via Base.metadata.create_all WITHOUT alembic_version & FTS5
    legacy_dir = tmp_path / "legacy_create_all"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy_db = legacy_dir / "thesis_manager.db"
    eng = create_engine(f"sqlite:///{legacy_db}", future=True)
    try:
        Base.metadata.create_all(bind=eng)
    finally:
        eng.dispose()
    before_tables = _sqlite_tables(legacy_db)
    assert "async_tasks" in before_tables
    assert "alembic_version" not in before_tables
    assert "literature_fts_jieba" not in before_tables

    res_legacy = _run_alembic(legacy_dir, "upgrade", "head")
    assert res_legacy.returncode == 0, f"alembic upgrade head failed on legacy DB:\n{res_legacy.stderr}"
    after_tables = _sqlite_tables(legacy_db)
    assert {"alembic_version", "literature_fts_jieba", "literature_fts_trigram"}.issubset(after_tables)


# ---------------------------------------------------------------------------
# Medium-01: CSRF Origin/Referer checks on setup/login, missing Origin+Referer, forged Host
# ---------------------------------------------------------------------------


def test_medium01_origin_referer_csrf_enforcement_in_production_mode(tmp_path: Path):
    prod_cfg = Settings(
        env="production",
        host="127.0.0.1",
        port=8765,
        data_dir=tmp_path / "prod_csrf",
        task_workers=1,
    )
    app = create_app(prod_cfg)

    with TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000)) as c:
        # 1. Cross-origin /auth/setup MUST be rejected (403)
        r_setup_evil = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
            headers={"Origin": "https://evil.example"},
        )
        assert r_setup_evil.status_code == 403
        assert r_setup_evil.json()["error"]["code"] == "CSRF_ORIGIN_MISMATCH"

        r_setup_evil_ref = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
            headers={"Referer": "https://evil.example/setup"},
        )
        assert r_setup_evil_ref.status_code == 403
        assert r_setup_evil_ref.json()["error"]["code"] == "CSRF_REFERER_MISMATCH"

        r_setup_cross_fetch = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert r_setup_cross_fetch.status_code == 403

        # Legitimate loopback setup succeeds
        r_setup_ok = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
            headers={"Origin": "http://127.0.0.1:8765"},
        )
        assert r_setup_ok.status_code == 201, r_setup_ok.text
        csrf = r_setup_ok.json()["csrf_token"]

        # 2. Cross-origin /auth/login MUST be rejected (403) and set NO session cookie
        with TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50001)) as anon:
            r_login_evil = anon.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": STRONG_PASSWORD},
                headers={"Origin": "https://evil.example"},
            )
            assert r_login_evil.status_code == 403
            assert r_login_evil.json()["error"]["code"] == "CSRF_ORIGIN_MISMATCH"
            assert "thesis_session" not in anon.cookies

            r_login_ref_evil = anon.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": STRONG_PASSWORD},
                headers={"Referer": "https://evil.example/phish"},
            )
            assert r_login_ref_evil.status_code == 403
            assert r_login_ref_evil.json()["error"]["code"] == "CSRF_REFERER_MISMATCH"

        # 3. Authenticated Cookie write request WITHOUT Origin AND WITHOUT Referer MUST be rejected (403)
        r_missing_origin = c.post(
            "/api/v1/tags",
            json={"name": "no-origin-tag"},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_missing_origin.status_code == 403
        assert r_missing_origin.json()["error"]["code"] == "CSRF_ORIGIN_MISSING"

        # 4. Origin: null MUST be rejected (403)
        r_null_origin = c.post(
            "/api/v1/tags",
            json={"name": "null-origin-tag"},
            headers={"X-CSRF-Token": csrf, "Origin": "null"},
        )
        assert r_null_origin.status_code == 403
        assert r_null_origin.json()["error"]["code"] == "CSRF_ORIGIN_MISMATCH"

        # 5. Spoofed Host: evil.attacker.com + Origin: http://evil.attacker.com MUST be rejected
        r_spoof_host = c.post(
            "/api/v1/tags",
            json={"name": "spoof-host-tag"},
            headers={
                "Host": "evil.attacker.com",
                "Origin": "http://evil.attacker.com",
                "X-CSRF-Token": csrf,
            },
        )
        assert r_spoof_host.status_code in (400, 403)

        # 6. Legitimate Referer-only or Origin Cookie write request succeeds
        r_ref_ok = c.post(
            "/api/v1/tags",
            json={"name": "referer-ok"},
            headers={"X-CSRF-Token": csrf, "Referer": "http://127.0.0.1:8765/library"},
        )
        assert r_ref_ok.status_code == 201

    # 7. Unit-test _validate_origin_and_csrf directly to confirm Host header is NEVER added to allowed
    fake_scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/tags",
        "headers": [
            (b"host", b"evil.attacker.com"),
            (b"origin", b"http://evil.attacker.com"),
            (b"x-csrf-token", b"tok123"),
            (b"cookie", b"thesis_csrf=tok123"),
        ],
    }
    fake_req = Request(fake_scope)
    with pytest.raises(AppError) as exc_info:
        _validate_origin_and_csrf(fake_req, prod_cfg, "tok123")
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "CSRF_ORIGIN_MISMATCH"


# ---------------------------------------------------------------------------
# Medium-02: Offline snapshot HTML sandbox CSP allows same-origin image rendering without scripts
# ---------------------------------------------------------------------------


def test_medium02_snapshot_html_csp_allows_localized_image_render_and_blocks_scripts(
    auth_client, app_instance, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    def fake_public_dns(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public_dns)

    sample_jpg = make_jpeg_with_exif()
    html_page = """<!doctype html>
<html>
<head><title>涉企网络生态离线快照图片渲染测试</title></head>
<body>
  <article>
    <h1>临江涉企案例快照</h1>
    <script>window.__pwned = true;</script>
    <p>包含本地化图片与被屏蔽的私网图片：</p>
    <img id="good" src="/img/evidence.jpg" alt="证据截图" />
    <img id="bad" src="http://127.0.0.1:8765/api/v1/system/health" alt="私网阻断" />
  </article>
</body>
</html>"""

    def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/case":
            return httpx.Response(200, text=html_page, headers={"Content-Type": "text/html; charset=utf-8"})
        if request.url.path == "/img/evidence.jpg":
            return httpx.Response(200, content=sample_jpg, headers={"Content-Type": "image/jpeg"})
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(mock_handler)
    try:
        r = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://case-archive.example.org/case", "localize_images": True},
            headers=hdrs,
        )
        assert r.status_code == 201, r.text
        lit_id = r.json()["id"]

        r_html = c.get(f"/api/v1/literature/{lit_id}/snapshot", params={"format": "html"})
        assert r_html.status_code == 200

        # Parse CSP header directives strictly
        csp = r_html.headers["content-security-policy"]
        directives = {}
        for part in csp.split(";"):
            part = part.strip()
            if not part:
                continue
            tokens = part.split()
            directives[tokens[0].lower()] = [t.lower() for t in tokens[1:]]

        assert directives.get("default-src") == ["'none'"]
        assert directives.get("script-src") == ["'none'"]
        assert "'self'" in directives.get("img-src", [])
        sandbox_tokens = directives.get("sandbox", [])
        assert "allow-same-origin" in sandbox_tokens, f"Missing allow-same-origin in CSP sandbox: {csp}"
        assert "allow-scripts" not in sandbox_tokens, f"Forbidden allow-scripts in CSP sandbox: {csp}"

        # Extract <img src> from returned HTML and verify authenticated browser load yields real image
        soup = BeautifulSoup(r_html.text, "html.parser")
        imgs_with_src = [img.get("src") for img in soup.find_all("img") if img.get("src")]
        assert len(imgs_with_src) == 1, f"Expected 1 localized img src, got {imgs_with_src}"
        img_url = str(imgs_with_src[0])
        assert img_url.startswith(f"/api/v1/literature/{lit_id}/files/")
        # SSRF private image URL must NOT remain in offline HTML
        assert "127.0.0.1" not in r_html.text

        # Same-origin authenticated request (with SameSite=Lax session cookie) renders real image
        r_img = c.get(img_url)
        assert r_img.status_code == 200
        assert r_img.headers["content-type"].startswith("image/jpeg")
        with Image.open(io.BytesIO(r_img.content)) as rendered:
            assert rendered.size == (64, 64)
            assert len(rendered.getexif()) == 0

        # Unauthenticated access to the localized image MUST still be denied (401)
        with TestClient(app_instance) as anon:
            assert anon.get(img_url).status_code == 401
    finally:
        app_instance.state.web_snapshot_transport = None


# ---------------------------------------------------------------------------
# Medium-03: Malformed .docx returns 4xx, batch upload isolates failures with zero orphans,
#            and invalid/cross-literature annotation file_asset_id returns 4xx (never 500)
# ---------------------------------------------------------------------------


def test_medium03_malformed_docx_returns_400_and_zero_orphans(auth_client, test_settings):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    docx_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    # Case 1: Missing _rels/.rels
    r1 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("broken_no_rels.docx", _make_docx_missing_rels(), docx_mime)},
        headers=hdrs,
    )
    assert r1.status_code == 400, f"Expected 400 (not 500), got {r1.status_code}: {r1.text}"
    assert r1.json()["error"]["code"] == "INVALID_DOCX"

    # Case 2: Has _rels/.rels but missing officeDocument relationship (python-docx KeyError)
    r2 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("broken_rel.docx", _make_docx_broken_office_rel(), docx_mime)},
        headers=hdrs,
    )
    assert r2.status_code == 400, f"Expected 400 (not 500), got {r2.status_code}: {r2.text}"
    assert r2.json()["error"]["code"] == "INVALID_DOCX"

    # Zero orphaned physical files on disk
    blobs = [p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]
    assert len(blobs) == 0


def test_medium03_batch_upload_isolates_broken_files_and_leaves_zero_orphans(
    auth_client, test_settings, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    docx_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    # 1. Batch with [good1.pdf, broken_no_rels.docx, broken_bad_rel.docx, good2.pdf]
    r_batch = c.post(
        "/api/v1/literature/upload/batch",
        files=[
            (
                "files",
                (
                    "good1.pdf",
                    make_sample_pdf(
                        title="Municipal Regulatory Reform in Shenzhen",
                        author="Author Alpha",
                        body_lines=["Alpha paper content", "DOI: 10.1000/batch.alpha.001"],
                    ),
                    "application/pdf",
                ),
            ),
            ("files", ("broken1.docx", _make_docx_missing_rels(), docx_mime)),
            ("files", ("broken2.docx", _make_docx_broken_office_rel(), docx_mime)),
            (
                "files",
                (
                    "good2.pdf",
                    make_sample_pdf(
                        title="Platform Ecosystem Compliance Framework",
                        author="Author Beta",
                        body_lines=["Beta paper content", "DOI: 10.1000/batch.beta.002"],
                    ),
                    "application/pdf",
                ),
            ),
        ],
        headers=hdrs,
    )
    assert r_batch.status_code == 202, r_batch.text
    task = _wait_task(c, r_batch.json()["id"])
    assert task["status"] == "completed", task
    assert len(task["result"]["imported_ids"]) == 2
    assert len(task["result"]["rejected_files"]) == 2
    assert {r["error"] for r in task["result"]["rejected_files"]} == {"INVALID_DOCX"}

    # Physical blobs MUST equal exact 2 persisted files (zero orphans)
    blobs = [p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]
    assert len(blobs) == 2

    # 2. Simulate unexpected runtime parser crash mid-batch on 2nd file -> 3rd file still succeeds & 0 orphans
    real_extract = lit_api._extract_document

    def flaky_extract(blob):
        if blob.original_filename == "crash_mid_batch.pdf":
            raise RuntimeError("simulated parser crash")
        return real_extract(blob)

    monkeypatch.setattr(lit_api, "_extract_document", flaky_extract)
    r_batch2 = c.post(
        "/api/v1/literature/upload/batch",
        files=[
            (
                "files",
                (
                    "good3.pdf",
                    make_sample_pdf(
                        title="Cross-Department Cyber Response Study",
                        author="Author Gamma",
                        body_lines=["Gamma paper content", "DOI: 10.1000/batch.gamma.003"],
                    ),
                    "application/pdf",
                ),
            ),
            (
                "files",
                (
                    "crash_mid_batch.pdf",
                    make_sample_pdf(
                        title="Simulated Parser Fault Document",
                        author="Author Fault",
                        body_lines=["Crash content", "DOI: 10.1000/batch.crash.004"],
                    ),
                    "application/pdf",
                ),
            ),
            (
                "files",
                (
                    "good4.pdf",
                    make_sample_pdf(
                        title="Enterprise Public Opinion Agile Governance",
                        author="Author Delta",
                        body_lines=["Delta paper content", "DOI: 10.1000/batch.delta.005"],
                    ),
                    "application/pdf",
                ),
            ),
        ],
        headers=hdrs,
    )
    assert r_batch2.status_code == 202
    task2 = _wait_task(c, r_batch2.json()["id"])
    assert task2["status"] == "completed", task2
    assert len(task2["result"]["imported_ids"]) == 2
    assert len(task2["result"]["rejected_files"]) == 1
    assert task2["result"]["rejected_files"][0]["error"] == "PARSE_FAILED"

    # Total physical blobs on disk must be exactly 2 + 2 = 4 (0 orphans from crash_mid_batch.pdf!)
    blobs_after = [p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]
    assert len(blobs_after) == 4


def test_medium03_annotation_validates_file_asset_id_existence_and_ownership(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    r1 = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "lit_one.pdf",
                make_sample_pdf(
                    title="Baoan District Cyber Ecology Empirical Report",
                    author="Li Wei",
                    body_lines=["Annotation target one", "DOI: 10.1000/ann.001"],
                ),
                "application/pdf",
            )
        },
        headers=hdrs,
    )
    r2 = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "lit_two.pdf",
                make_sample_pdf(
                    title="Comparative Analysis of Urban Digital Regulation",
                    author="Chen Ming",
                    body_lines=["Annotation target two", "DOI: 10.1000/ann.002"],
                ),
                "application/pdf",
            )
        },
        headers=hdrs,
    )
    assert r1.status_code == 201 and r2.status_code == 201
    lit1 = r1.json()
    lit2 = r2.json()

    base_payload = {
        "page_number": 1,
        "rects": [{"x": 0.1, "y": 0.1, "width": 0.3, "height": 0.05}],
        "quoted_text": "test",
    }

    # Non-existent file_asset_id -> 404 (NEVER 500 IntegrityError)
    r_missing = c.post(
        f"/api/v1/literature/{lit1['id']}/annotations",
        json={**base_payload, "file_asset_id": "non-existent-asset-id"},
        headers=hdrs,
    )
    assert r_missing.status_code == 404

    # Cross-literature file_asset_id -> 400 FILE_ASSET_NOT_ATTACHED
    r_cross = c.post(
        f"/api/v1/literature/{lit1['id']}/annotations",
        json={**base_payload, "file_asset_id": lit2["primary_file_id"]},
        headers=hdrs,
    )
    assert r_cross.status_code == 400
    assert r_cross.json()["error"]["code"] == "FILE_ASSET_NOT_ATTACHED"

    # Valid file_asset_id belonging to lit1 -> 201 Created
    r_ok = c.post(
        f"/api/v1/literature/{lit1['id']}/annotations",
        json={**base_payload, "file_asset_id": lit1["primary_file_id"]},
        headers=hdrs,
    )
    assert r_ok.status_code == 201
    assert r_ok.json()["file_asset_id"] == lit1["primary_file_id"]


# ---------------------------------------------------------------------------
# Medium-04: on_duplicate="replace" cleans old primary file/blob and enforces If-Match lock
# ---------------------------------------------------------------------------


def test_medium04_replace_cleans_old_primary_file_and_enforces_if_match_lock(auth_client, test_settings):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    pdf_v1 = make_sample_pdf(title="Replace Lifecycle Study", body_lines=["Version 1 draft text 2025"])
    pdf_v2 = make_sample_pdf(title="Replace Lifecycle Study", body_lines=["Version 2 final text 2025"])
    sha_v1 = hashlib.sha256(pdf_v1).hexdigest()

    r1 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("v1.pdf", pdf_v1, "application/pdf")},
        headers=hdrs,
    )
    assert r1.status_code == 201
    lit = r1.json()
    lit_id = lit["id"]
    old_asset_id = lit["primary_file_id"]
    assert len([p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]) == 1

    # 1. Missing both target_version and If-Match -> 428 VERSION_REQUIRED (no orphan blob)
    r_no_ver = c.post(
        "/api/v1/literature/upload",
        files={"file": ("v2.pdf", pdf_v2, "application/pdf")},
        data={"on_duplicate": "replace", "target_literature_id": lit_id},
        headers=hdrs,
    )
    assert r_no_ver.status_code == 428
    assert len([p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]) == 1

    # 2. Stale If-Match -> 409 VERSION_CONFLICT (no orphan blob)
    r_stale = c.post(
        "/api/v1/literature/upload",
        files={"file": ("v2.pdf", pdf_v2, "application/pdf")},
        data={"on_duplicate": "replace", "target_literature_id": lit_id},
        headers={**hdrs, "If-Match": '"v99"'},
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["error"]["code"] == "VERSION_CONFLICT"
    assert len([p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]) == 1

    # 3. Valid replace using ONLY If-Match header (no target_version form field) -> 201
    r_rep = c.post(
        "/api/v1/literature/upload",
        files={"file": ("v2.pdf", pdf_v2, "application/pdf")},
        data={"on_duplicate": "replace", "target_literature_id": lit_id},
        headers={**hdrs, "If-Match": '"v1"'},
    )
    assert r_rep.status_code == 201, r_rep.text
    updated = r_rep.json()
    assert updated["version"] == 2
    assert r_rep.headers["etag"] == '"v2"'
    # Exactly ONE primary file (v2.pdf); v1.pdf link & physical blob MUST be gone
    file_pairs = [(f["original_filename"], f["role"]) for f in updated["files"]]
    assert file_pairs == [("v2.pdf", "primary")], f"Unexpected files after replace: {file_pairs}"
    assert updated["primary_file_id"] != old_asset_id
    assert len([p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]) == 1

    # Old file asset download returns 404, and old SHA-256 no longer matches exact duplicate
    assert c.get(f"/api/v1/literature/{lit_id}/files/{old_asset_id}").status_code == 404
    dup_chk = c.post("/api/v1/literature/check-duplicate", json={"sha256": sha_v1}, headers=hdrs).json()
    assert dup_chk["has_duplicates"] is False


# ---------------------------------------------------------------------------
# Medium-05: Collection parent cycle rejection (self, A <-> B, A -> B -> C -> A)
# ---------------------------------------------------------------------------


def test_medium05_collection_rejects_multi_node_parent_cycles(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    col_a = c.post("/api/v1/collections", json={"name": "Folder A"}, headers=hdrs).json()
    col_b = c.post(
        "/api/v1/collections",
        json={"name": "Folder B", "parent_id": col_a["id"]},
        headers=hdrs,
    ).json()
    col_c = c.post(
        "/api/v1/collections",
        json={"name": "Folder C", "parent_id": col_b["id"]},
        headers=hdrs,
    ).json()

    # Self-cycle A -> A
    r_self = c.patch(
        f"/api/v1/collections/{col_a['id']}",
        json={"version": 1, "parent_id": col_a["id"]},
        headers=hdrs,
    )
    assert r_self.status_code == 400
    assert r_self.json()["error"]["code"] == "INVALID_PARENT"

    # 2-node cycle A <-> B
    r_2node = c.patch(
        f"/api/v1/collections/{col_a['id']}",
        json={"version": 1, "parent_id": col_b["id"]},
        headers=hdrs,
    )
    assert r_2node.status_code == 400
    assert r_2node.json()["error"]["code"] == "INVALID_PARENT"

    # 3-node cycle A -> B -> C -> A
    r_3node = c.patch(
        f"/api/v1/collections/{col_a['id']}",
        json={"version": 1, "parent_id": col_c["id"]},
        headers=hdrs,
    )
    assert r_3node.status_code == 400
    assert r_3node.json()["error"]["code"] == "INVALID_PARENT"

    # Valid reparenting (detach C to root) succeeds
    r_ok = c.patch(
        f"/api/v1/collections/{col_c['id']}",
        json={"version": 1, "parent_id": None},
        headers=hdrs,
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["parent_id"] is None


# ---------------------------------------------------------------------------
# Low-01, Low-02, Low-03 regressions
# ---------------------------------------------------------------------------


def test_low01_docx_body_year_beats_default_2013_template_date(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    docx_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    # python-docx blank template has created=2013-12-23T23:15:00Z
    d1 = docx.Document()
    d1.add_heading("临江区涉企网络生态专项通知", level=1)
    d1.add_paragraph("依据临江数据〔2025〕15号文件，现开展涉企侵权线索快速核查。")
    buf1 = io.BytesIO()
    d1.save(buf1)

    r1 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("notice_2025.docx", buf1.getvalue(), docx_mime)},
        headers=hdrs,
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["year"] == 2025

    # Document with no year anywhere must NOT falsely report 2013 template year
    d2 = docx.Document()
    d2.add_paragraph("无年份测试正文内容。")
    buf2 = io.BytesIO()
    d2.save(buf2)
    r2 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("no_year.docx", buf2.getvalue(), docx_mime)},
        headers=hdrs,
    )
    assert r2.status_code == 201
    assert r2.json()["year"] is None


def test_low02_bib_content_length_cap_and_startup_stale_task_recovery(auth_client, app_instance):
    # 1. BibliographyImportRequest enforces max_length
    with pytest.raises(ValidationError):
        BibliographyImportRequest(content="A" * (20 * 1024 * 1024 + 10))

    # 2. Stale pending/running tasks left by crash are archived to failed on TaskManager startup
    dbm = app_instance.state.db
    with dbm.write_session() as db:
        t_run = AsyncTask(task_type="batch_upload", status="running", progress=40, created_by="admin")
        t_pend = AsyncTask(task_type="fts_reindex", status="pending", progress=0, created_by="admin")
        db.add_all([t_run, t_pend])
        db.flush()
        run_id, pend_id = t_run.id, t_pend.id

    tm_restarted = TaskManager(dbm, max_workers=1)
    try:
        c = auth_client["client"]
        r_run = c.get(f"/api/v1/tasks/{run_id}").json()
        r_pend = c.get(f"/api/v1/tasks/{pend_id}").json()
        assert r_run["status"] == "failed"
        assert r_pend["status"] == "failed"
        assert r_run["finished_at"] is not None

        health = c.get("/api/v1/system/health").json()
        assert health["async_tasks_running"] == 0
        assert health["async_tasks_pending"] == 0
    finally:
        tm_restarted.shutdown()


def test_low03_audit_sensitive_keys_redacted_and_snapshot_url_dedup(auth_client, app_instance, monkeypatch):
    # 1. Sensitive content keys are automatically redacted in audit detail
    sanitized = sanitize_detail(
        {
            "abstract": "未公开内部统计口径摘要",
            "quoted_text": "受访对象原话",
            "comment": "涉企真实案件批注",
            "snapshot_md": "# 内部抓取正文",
            "safe_key": "ok_value",
        }
    )
    assert sanitized["abstract"] == "[REDACTED]"
    assert sanitized["quoted_text"] == "[REDACTED]"
    assert sanitized["comment"] == "[REDACTED]"
    assert sanitized["snapshot_md"] == "[REDACTED]"
    assert sanitized["safe_key"] == "ok_value"

    # 2. Optional URL duplicate detection on web snapshot
    def fake_public_dns(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public_dns)
    app_instance.state.web_snapshot_transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200,
            text="<html><head><title>Dedupe Test</title></head><body><p>Body</p></body></html>",
            headers={"Content-Type": "text/html; charset=utf-8"},
        )
    )
    try:
        c = auth_client["client"]
        hdrs = auth_client["headers"]
        r1 = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://dedup.example.org/post/1", "localize_images": False},
            headers=hdrs,
        )
        assert r1.status_code == 201

        r2 = c.post(
            "/api/v1/literature/web-snapshot",
            json={
                "url": "https://dedup.example.org/post/1/",
                "localize_images": False,
                "on_duplicate": "detect",
            },
            headers=hdrs,
        )
        assert r2.status_code == 409
        assert r2.json()["error"]["code"] == "DUPLICATE_DETECTED"
        assert r2.json()["error"]["details"]["match_level"] == "exact_url"
    finally:
        app_instance.state.web_snapshot_transport = None
