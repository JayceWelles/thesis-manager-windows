"""Tests for authentication, no default credentials, setup wizard, rate limiting, CSRF, and config security."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from tests.conftest import STRONG_PASSWORD


def test_forbid_non_loopback_host_binding(tmp_path):
    with pytest.raises(ValueError, match="0.0.0.0"):
        Settings(host="0.0.0.0", data_dir=tmp_path / "d1")
    with pytest.raises(ValueError):
        Settings(host="192.168.1.10", data_dir=tmp_path / "d2")
    s = Settings(host="127.0.0.1", data_dir=tmp_path / "d3")
    assert s.host == "127.0.0.1"


def test_no_default_credentials_and_unauthenticated_denied(client: TestClient):
    # Fresh instance has no default account
    status = client.get("/api/v1/auth/setup-status")
    assert status.status_code == 200
    assert status.json() == {"initialized": False, "setup_allowed": True}

    # Common default credentials must fail
    for user, pwd in [("admin", "admin"), ("admin", "admin123"), ("admin", "123456"), ("root", "root")]:
        r = client.post("/api/v1/auth/login", json={"username": user, "password": pwd})
        assert r.status_code in (401, 429)

    # Protected endpoints must reject unauthenticated requests
    for path in (
        "/api/v1/auth/me",
        "/api/v1/literature",
        "/api/v1/search?q=临江",
        "/api/v1/collections",
        "/api/v1/tags",
        "/api/v1/tasks",
        "/api/v1/system/health",
        "/api/v1/audit-logs",
        "/api/v1/openapi.json",
        "/api/v1/docs",
    ):
        resp = client.get(path)
        assert resp.status_code == 401, f"{path} unexpectedly returned {resp.status_code}"


def test_setup_wizard_blocks_proxied_remote_and_weak_password(client: TestClient):
    # Reject setup when reverse-proxy / tailscale forwarding headers are present
    r_proxy = client.post(
        "/api/v1/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        headers={"X-Forwarded-For": "100.64.0.9"},
    )
    assert r_proxy.status_code == 403
    assert r_proxy.json()["error"]["code"] == "SETUP_LOOPBACK_ONLY"

    r_ts = client.post(
        "/api/v1/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        headers={"Tailscale-User-Login": "user@example.com"},
    )
    assert r_ts.status_code == 403

    # Reject weak password
    r_weak = client.post(
        "/api/v1/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": "weakpassword1"},
    )
    assert r_weak.status_code == 400
    assert r_weak.json()["error"]["code"] == "WEAK_PASSWORD"

    # Valid localhost setup succeeds and sets HttpOnly + SameSite cookie
    r_ok = client.post(
        "/api/v1/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
    )
    assert r_ok.status_code == 201
    set_cookie_headers = r_ok.headers.get_list("set-cookie")
    session_cookie_hdr = [h for h in set_cookie_headers if h.startswith("thesis_session=")][0]
    assert "httponly" in session_cookie_hdr.lower()
    assert "samesite=lax" in session_cookie_hdr.lower()

    # Second setup attempt must fail with 409
    r_dup = client.post(
        "/api/v1/auth/setup",
        json={"username": "other", "display_name": "Other", "password": STRONG_PASSWORD},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "ALREADY_INITIALIZED"

    # Setup status now initialized
    st = client.get("/api/v1/auth/setup-status").json()
    assert st == {"initialized": True, "setup_allowed": False}


def test_wrong_password_rate_limit_and_backoff(app_instance):
    with TestClient(app_instance) as c:
        r = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        )
        assert r.status_code == 201

    # Fresh unauthenticated client triggers failed logins until exponential backoff engages
    with TestClient(app_instance) as bad:
        statuses = []
        for _ in range(6):
            res = bad.post("/api/v1/auth/login", json={"username": "admin", "password": "WrongPassword!123"})
            statuses.append(res.status_code)
            if res.status_code == 429:
                assert int(res.headers.get("Retry-After", "0")) >= 1
                break
        assert 401 in statuses
        assert 429 in statuses


def test_csrf_protection_and_logout_all(app_instance):
    with TestClient(app_instance) as c1:
        setup = c1.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        )
        assert setup.status_code == 201
        csrf1 = setup.json()["csrf_token"]

        # State-changing request without CSRF token must be rejected (403)
        r_no_csrf = c1.post(
            "/api/v1/tags",
            json={"name": "no-csrf"},
            headers={"Origin": "http://127.0.0.1:8765"},
        )
        assert r_no_csrf.status_code == 403
        assert r_no_csrf.json()["error"]["code"] == "CSRF_TOKEN_INVALID"

        # State-changing request with bad Origin must be rejected (403)
        r_bad_origin = c1.post(
            "/api/v1/tags",
            json={"name": "bad-origin"},
            headers={"X-CSRF-Token": csrf1, "Origin": "https://evil.example"},
        )
        assert r_bad_origin.status_code == 403
        assert r_bad_origin.json()["error"]["code"] == "CSRF_ORIGIN_MISMATCH"

        # Valid CSRF token + allowed Origin succeeds
        r_ok = c1.post(
            "/api/v1/tags",
            json={"name": "敏捷治理"},
            headers={"X-CSRF-Token": csrf1, "Origin": "http://127.0.0.1:8765"},
        )
        assert r_ok.status_code == 201

        # Second browser session logs in
        with TestClient(app_instance) as c2:
            login2 = c2.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": STRONG_PASSWORD},
            )
            assert login2.status_code == 200
            assert c2.get("/api/v1/auth/me").status_code == 200

            # Logout-all from c1 revokes BOTH c1 and c2 sessions
            lo = c1.post(
                "/api/v1/auth/logout-all",
                headers={"X-CSRF-Token": csrf1, "Origin": "http://127.0.0.1:8765"},
            )
            assert lo.status_code == 200
            assert lo.json()["revoked_count"] >= 2

            assert c1.get("/api/v1/auth/me").status_code == 401
            assert c2.get("/api/v1/auth/me").status_code == 401
