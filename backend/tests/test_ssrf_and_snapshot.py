"""Tests for SSRF defenses (schemes, private/loopback/Tailscale CGNAT/IPv6/redirect/DNS) and offline web snapshots."""

from __future__ import annotations

import socket

import httpx
import pytest

from tests.conftest import make_jpeg_with_exif


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.com/file.txt",
        "gopher://127.0.0.1:6379/_INFO",
        "http://127.0.0.1:8765/api/v1/system/health",
        "http://localhost:8765/",
        "http://10.0.0.1/internal",
        "http://172.16.0.5/admin",
        "http://192.168.1.1/router",
        "http://100.64.0.10/tailscale-node",
        "http://100.100.100.100/tailscale-magic",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[fc00::1]/",
        "http://[fd7a:115c:a1e0::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://user:pass@93.184.216.34/",
    ],
)
def test_ssrf_direct_blocked_samples(auth_client, bad_url: str):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    resp = c.post(
        "/api/v1/literature/web-snapshot",
        json={"url": bad_url},
        headers=hdrs,
    )
    assert resp.status_code == 400, f"SSRF URL was NOT blocked: {bad_url} -> {resp.status_code} {resp.text}"
    assert resp.json()["error"]["code"].startswith("SSRF_")


def test_ssrf_dns_private_ip_and_redirect_revalidation(auth_client, app_instance, monkeypatch):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. Domain resolving to Tailscale CGNAT IP must be blocked
    def fake_getaddrinfo_private(host, port, *args, **kwargs):
        if host == "rebind.example.org":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.88.12.34", port))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_private)

    r_dns = c.post(
        "/api/v1/literature/web-snapshot",
        json={"url": "https://rebind.example.org/policy"},
        headers=hdrs,
    )
    assert r_dns.status_code == 400
    assert r_dns.json()["error"]["code"] == "SSRF_IP_BLOCKED"

    # 2. Public URL redirecting (302) to 127.0.0.1 or Tailscale IP MUST be blocked on redirect hop!
    def redirect_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "public-redirect.example.org":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:8765/api/v1/auth/me"})
        return httpx.Response(200, text="should never reach")

    app_instance.state.web_snapshot_transport = httpx.MockTransport(redirect_handler)
    try:
        r_redir = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://public-redirect.example.org/article"},
            headers=hdrs,
        )
        assert r_redir.status_code == 400
        assert r_redir.json()["error"]["code"] in ("SSRF_IP_BLOCKED", "SSRF_PORT_BLOCKED")
    finally:
        app_instance.state.web_snapshot_transport = None


def test_web_snapshot_success_sanitizes_xss_localizes_image_and_respects_offline_mode(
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
<head>
  <title>临江区优化涉企网络营商环境公告</title>
  <meta name="author" content="临江市临江区数据局" />
  <meta property="article:published_time" content="2025-06-15" />
</head>
<body>
  <article>
    <h1>临江区优化涉企网络营商环境公告</h1>
    <script>alert('malicious xss')</script>
    <p onclick="evil()">为保护辖区企业合法权益，建立涉企网络生态敏捷治理机制。</p>
    <img src="/static/banner.jpg" alt="现场图" />
  </article>
</body>
</html>"""

    def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/notice":
            return httpx.Response(200, text=html_page, headers={"Content-Type": "text/html; charset=utf-8"})
        if request.url.path == "/static/banner.jpg":
            return httpx.Response(200, content=sample_jpg, headers={"Content-Type": "image/jpeg"})
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(mock_handler)
    try:
        r = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://gov-news.example.org/notice", "localize_images": True},
            headers=hdrs,
        )
        assert r.status_code == 201, r.text
        lit = r.json()
        assert lit["item_type"] == "webpage"
        assert lit["title"] == "临江区优化涉企网络营商环境公告"
        assert lit["accessed_date"] != ""
        assert lit["snapshot_fetched_at"] is not None
        # 1 localized image + 1 sanitized html snapshot
        roles = {f["role"] for f in lit["files"]}
        assert "snapshot_html" in roles
        assert "snapshot_image" in roles

        # Verify HTML snapshot has stripped <script> & onclick, rewrote <img> to local API, and sends safe sandbox CSP
        r_html = c.get(f"/api/v1/literature/{lit['id']}/snapshot", params={"format": "html"})
        assert r_html.status_code == 200
        assert "<script>" not in r_html.text
        assert "onclick=" not in r_html.text
        assert f"/api/v1/literature/{lit['id']}/files/" in r_html.text
        csp = r_html.headers["content-security-policy"].lower()
        assert "sandbox allow-same-origin" in csp
        assert "allow-scripts" not in csp
        assert "script-src 'none'" in csp

        # Verify Markdown snapshot JSON
        r_md = c.get(f"/api/v1/literature/{lit['id']}/snapshot")
        assert r_md.status_code == 200
        assert "敏捷治理" in r_md.json()["markdown"]

        # Enable strict offline mode -> web snapshot MUST be rejected (403)
        r_off = c.patch(
            "/api/v1/system/settings",
            json={"strict_offline_mode": True},
            headers=hdrs,
        )
        assert r_off.status_code == 200
        r_blocked = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://gov-news.example.org/notice"},
            headers=hdrs,
        )
        assert r_blocked.status_code == 403
        assert r_blocked.json()["error"]["code"] == "STRICT_OFFLINE_MODE"
    finally:
        app_instance.state.web_snapshot_transport = None
