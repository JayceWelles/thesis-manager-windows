"""Regression tests for AUDIT-PHASE1-REAUDIT4 findings (Reaudit4 Medium-01 / Medium-02 / Medium-03).

* M-01: malformed bracket URLs / illegal ports made ``urllib.parse`` raise ``ValueError`` -> 500
  (SSRF validation, snapshot <img src>, redirect Location, URL dedup, Referer CSRF check).
* M-02: unbounded integers (>= 2**63 / < -2**63) reached SQLite -> ``OverflowError`` -> 500.
* M-03: lone UTF-16 surrogates (``\\uD800``-``\\uDFFF``) broke the 422 handler, custom_metadata
  (persistent DB poisoning of the literature list) and CSL-JSON import.
"""

from __future__ import annotations

import io
import json
import socket

import httpx
import pytest
from bs4 import BeautifulSoup
from PIL import Image
from sqlalchemy import text

from app.api.literature import _normalize_url
from app.core.exceptions import AppError, SecurityError, _sanitize_json_value
from app.core.input_safety import (
    db_json_deserializer,
    db_json_serializer,
    json_contains_lone_surrogate,
    safe_urljoin,
    safe_urlparse,
)
from app.services.web_snapshot import validate_ssrf_url
from tests.conftest import STRONG_PASSWORD, make_sample_pdf

TWO_63 = 2**63  # 9223372036854775808 (first value SQLite INTEGER cannot bind)
NEG_TWO_63_MINUS_1 = -(2**63) - 1  # -9223372036854775809
HUGE_20_DIGITS = 100000000000000000000


def _fake_public_dns(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def _jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (200, 40, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def _json_headers(auth_client) -> dict[str, str]:
    return {**auth_client["headers"], "Content-Type": "application/json", "Connection": "close"}


def _assert_utf8_json(resp: httpx.Response) -> dict:
    """Response body must be strictly valid UTF-8 JSON (never a 500 HTML/text body)."""
    raw = resp.content
    raw.decode("utf-8")  # strict
    return json.loads(raw)


# ===========================================================================
# Reaudit4-Medium-01: urllib.parse ValueError on malformed bracket URLs / ports
# ===========================================================================

MALFORMED_SNAPSHOT_URLS = [
    "http://[::1/test",
    "http://example.com:99999/test",
    "http://example.com:abc/test",
    "http://exam]ple.com/test",
    "https://[2025]/policy",
    "https://93.184.216.34:99999/x",
    "https://93.184.216.34:-1/x",
]


@pytest.mark.parametrize("bad_url", MALFORMED_SNAPSHOT_URLS)
def test_reaudit4_m01_validate_ssrf_url_malformed_raises_security_error(bad_url: str):
    with pytest.raises(SecurityError) as ei:
        validate_ssrf_url(bad_url)
    assert ei.value.status_code == 400
    assert ei.value.code.startswith("SSRF_")


@pytest.mark.parametrize("bad_url", MALFORMED_SNAPSHOT_URLS)
def test_reaudit4_m01_web_snapshot_malformed_url_returns_400_never_500(auth_client, bad_url: str):
    c = auth_client["client"]
    resp = c.post(
        "/api/v1/literature/web-snapshot",
        json={"url": bad_url},
        headers=auth_client["headers"],
    )
    assert resp.status_code == 400, f"{bad_url} -> {resp.status_code} {resp.text}"
    assert resp.json()["error"]["code"].startswith("SSRF_")


def test_reaudit4_m01_invalid_idna_hostname_returns_400_dns_failed(monkeypatch):
    def _idna_fail(host, port, *args, **kwargs):
        raise UnicodeError("encoding with 'idna' codec failed (UnicodeError: label empty or too long)")

    monkeypatch.setattr(socket, "getaddrinfo", _idna_fail)
    with pytest.raises(AppError) as ei:
        validate_ssrf_url("https://a..b.example.org/x")
    assert ei.value.status_code == 400
    assert ei.value.code == "DNS_RESOLUTION_FAILED"


def test_reaudit4_m01_safe_url_helpers_are_total():
    assert safe_urlparse("http://[::1/a") is None
    assert safe_urlparse("http://exam]ple.com/a") is None
    assert safe_urljoin("https://93.184.216.34/page", "http://[::1/broken.jpg") is None
    assert safe_urljoin("https://93.184.216.34/page", "//exam]ple.com/x") is None
    assert safe_urljoin("https://93.184.216.34/page", "/ok.png") == "https://93.184.216.34/ok.png"


def test_reaudit4_m01_bad_img_src_only_strips_that_image_page_still_archived(
    auth_client, app_instance, monkeypatch
):
    c = auth_client["client"]
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)
    jpeg = _jpeg_bytes()
    page = (
        "<html><head><title>坏图页面</title></head><body><article><p>Valid text</p>"
        '<img src="http://[::1/broken.jpg">'
        '<img src="https://93.184.216.34:99999/broken.jpg">'
        '<img src="//exam]ple.com/x.png">'
        '<img src="http://example.com:abc/y.png">'
        '<img src="https://93.184.216.34/ok.png">'
        "</article></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/page-bad-img":
            return httpx.Response(200, text=page, headers={"Content-Type": "text/html; charset=utf-8"})
        if request.url.path == "/ok.png":
            return httpx.Response(200, content=jpeg, headers={"Content-Type": "image/jpeg"})
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(handler)
    try:
        resp = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://93.184.216.34/page-bad-img"},
            headers=auth_client["headers"],
        )
        assert resp.status_code == 201, resp.text
        lit = resp.json()
        assert [f["role"] for f in lit["files"]].count("snapshot_image") == 1

        r_html = c.get(f"/api/v1/literature/{lit['id']}/snapshot", params={"format": "html"})
        assert r_html.status_code == 200
        imgs = BeautifulSoup(r_html.text, "html.parser").find_all("img")
        assert len(imgs) == 5
        with_src = [i for i in imgs if i.get("src")]
        assert len(with_src) == 1
        assert with_src[0]["src"].startswith(f"/api/v1/literature/{lit['id']}/files/")
        assert "[::1" not in r_html.text and "exam]ple" not in r_html.text
        assert "Valid text" in r_html.text
    finally:
        app_instance.state.web_snapshot_transport = None


@pytest.mark.parametrize(
    "location",
    [
        "http://exam]ple.com/target",
        "//exam]ple.com/x",
        "http://[::1/target",
        "https://93.184.216.34:99999/target",
        "https://93.184.216.34:abc/target",
    ],
)
def test_reaudit4_m01_malformed_redirect_location_never_500(
    auth_client, app_instance, monkeypatch, location: str
):
    c = auth_client["client"]
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/redir":
            return httpx.Response(302, headers={"Location": location})
        return httpx.Response(200, text="<html><body><p>should not reach</p></body></html>")

    app_instance.state.web_snapshot_transport = httpx.MockTransport(handler)
    try:
        resp = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://93.184.216.34/redir"},
            headers=auth_client["headers"],
        )
        assert resp.status_code in (400, 502), f"{location} -> {resp.status_code} {resp.text}"
        code = resp.json()["error"]["code"]
        assert code in {"INVALID_REDIRECT", "SSRF_INVALID_URL", "FETCH_FAILED"}, code
    finally:
        app_instance.state.web_snapshot_transport = None


def test_reaudit4_m01_normalize_url_safe_fallback():
    assert _normalize_url("http://[2025]/policy") == "http://[2025]/policy"
    assert _normalize_url("  http://exam]ple.com/x  ") == "http://exam]ple.com/x"
    assert _normalize_url("HTTPS://Example.COM/a/") == "https://example.com/a"


def test_reaudit4_m01_dirty_legacy_url_does_not_break_snapshot_dedup(
    auth_client, app_instance, monkeypatch
):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)

    # New writes with unparsable URLs are now rejected with 422 (create + update)
    for bad in ("http://[2025]/policy", "http://example.com:99999/a", "http://exam]ple.com/x", "http://a\x00b.com/"):
        r_bad = c.post("/api/v1/literature", json={"title": "Bad URL", "url": bad}, headers=hdrs)
        assert r_bad.status_code == 422, f"{bad!r} -> {r_bad.status_code} {r_bad.text}"
    r_ok = c.post("/api/v1/literature", json={"title": "Legacy Bracket URL Record", "url": "https://ok.example.org/a"}, headers=hdrs)
    assert r_ok.status_code == 201, r_ok.text
    lit_id = r_ok.json()["id"]
    r_patch = c.patch(f"/api/v1/literature/{lit_id}", json={"version": 1, "url": "http://[2025]/policy"}, headers=hdrs)
    assert r_patch.status_code == 422, r_patch.text

    # Simulate a legacy dirty row already present in the DB (written before this fix)
    dbm = app_instance.state.db
    with dbm.write_session() as db:
        db.execute(text("UPDATE literature SET url = :u WHERE id = :i"), {"u": "http://[2025]/policy", "i": lit_id})

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="<html><head><title>Normal</title></head><body><article><p>Body</p></article></body></html>",
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    app_instance.state.web_snapshot_transport = httpx.MockTransport(handler)
    try:
        resp = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://93.184.216.34/normal-article", "on_duplicate": "detect"},
            headers=auth_client["headers"],
        )
        assert resp.status_code == 201, resp.text
        # Re-snapshot the same URL: dedup still works (409) despite the dirty row
        resp2 = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://93.184.216.34/normal-article", "on_duplicate": "detect"},
            headers=auth_client["headers"],
        )
        assert resp2.status_code == 409, resp2.text
        assert resp2.json()["error"]["code"] == "DUPLICATE_DETECTED"
    finally:
        app_instance.state.web_snapshot_transport = None

    assert c.get("/api/v1/literature").status_code == 200


@pytest.mark.parametrize(
    "bad_referer",
    ["http://[::1/evil", "http://exam]ple.com/x", "http://127.0.0.1:99999/x", "http://[2025]/x"],
)
def test_reaudit4_m01_malformed_referer_returns_403_never_500(auth_client, bad_referer: str):
    c = auth_client["client"]

    # 1. Login (no cookie required) with malformed Referer -> 403
    r_login = c.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": STRONG_PASSWORD},
        headers={"Referer": bad_referer, "Connection": "close"},
    )
    assert r_login.status_code == 403, f"{bad_referer} -> {r_login.status_code} {r_login.text}"
    assert r_login.json()["error"]["code"] == "CSRF_REFERER_MISMATCH"

    # 2. Cookie-authenticated write with malformed Referer -> 403
    r_write = c.post(
        "/api/v1/literature",
        json={"title": "Referer probe"},
        headers={**auth_client["headers"], "Referer": bad_referer},
    )
    assert r_write.status_code == 403, f"{bad_referer} -> {r_write.status_code} {r_write.text}"
    assert r_write.json()["error"]["code"] == "CSRF_REFERER_MISMATCH"

    # Sanity: a well-formed whitelisted Referer still works
    r_good = c.post(
        "/api/v1/literature",
        json={"title": "Referer ok"},
        headers={**auth_client["headers"], "Referer": "http://127.0.0.1:8765/app"},
    )
    assert r_good.status_code == 201, r_good.text


# ===========================================================================
# Reaudit4-Medium-02: SQLite 64-bit INTEGER overflow on unbounded int params
# ===========================================================================


def test_reaudit4_m02_pagination_offset_and_year_filters_bounded_422(auth_client):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    r = c.post(
        "/api/v1/literature",
        json={"title": "临江市临江区城中村综合治理研究", "year": 2024, "authors": ["张三"]},
        headers=hdrs,
    )
    assert r.status_code == 201, r.text

    for path in ("/api/v1/literature", "/api/v1/tasks", "/api/v1/audit-logs"):
        for bad in (TWO_63, HUGE_20_DIGITS, 10_000_001, -1):
            resp = c.get(path, params={"offset": str(bad)})
            assert resp.status_code == 422, f"{path} offset={bad} -> {resp.status_code} {resp.text}"
            _assert_utf8_json(resp)
        assert c.get(path, params={"offset": "10000000"}).status_code == 200
        assert c.get(path, params={"offset": "0"}).status_code == 200

    for bad_year in (TWO_63, NEG_TWO_63_MINUS_1, HUGE_20_DIGITS, 999, 2101):
        resp = c.get("/api/v1/literature", params={"year": str(bad_year)})
        assert resp.status_code == 422, f"/literature year={bad_year} -> {resp.status_code}"
    r_year = c.get("/api/v1/literature", params={"year": "2024"})
    assert r_year.status_code == 200 and r_year.json()["total"] == 1

    # /search: the FTS query HITS a record, so the year filter would reach SQLite pre-fix
    r_hit = c.get("/api/v1/search", params={"q": "临江"})
    assert r_hit.status_code == 200 and r_hit.json()["total"] >= 1
    for bad_year in (TWO_63, NEG_TWO_63_MINUS_1, HUGE_20_DIGITS):
        resp = c.get("/api/v1/search", params={"q": "临江", "year": str(bad_year)})
        assert resp.status_code == 422, f"/search year={bad_year} -> {resp.status_code} {resp.text}"
    for bad_off in (TWO_63, HUGE_20_DIGITS, 10_000_001):
        resp = c.get("/api/v1/search", params={"q": "临江", "offset": str(bad_off)})
        assert resp.status_code == 422, f"/search offset={bad_off} -> {resp.status_code}"
    r_ok = c.get("/api/v1/search", params={"q": "临江", "year": "2024"})
    assert r_ok.status_code == 200 and r_ok.json()["total"] >= 1

    # DuplicateCheckRequest.year aligned with the year range
    r_dup = c.post("/api/v1/literature/check-duplicate", json={"title": "Test", "year": HUGE_20_DIGITS}, headers=hdrs)
    assert r_dup.status_code == 422, r_dup.text
    r_dup_ok = c.post("/api/v1/literature/check-duplicate", json={"title": "Test", "year": 2024}, headers=hdrs)
    assert r_dup_ok.status_code == 200, r_dup_ok.text


def test_reaudit4_m02_collection_sort_order_bounded_422(auth_client):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    for bad in (TWO_63, NEG_TWO_63_MINUS_1, 1_000_001, -1_000_001):
        r = c.post("/api/v1/collections", content=json.dumps({"name": "OverflowCol", "sort_order": bad}), headers=hdrs)
        assert r.status_code == 422, f"sort_order={bad} -> {r.status_code} {r.text}"
    r_ok = c.post("/api/v1/collections", json={"name": "EdgeCol", "sort_order": 1_000_000}, headers=hdrs)
    assert r_ok.status_code == 201, r_ok.text
    col = r_ok.json()
    r_min = c.post("/api/v1/collections", json={"name": "EdgeColMin", "sort_order": -1_000_000}, headers=hdrs)
    assert r_min.status_code == 201, r_min.text
    for bad in (TWO_63, NEG_TWO_63_MINUS_1):
        r_patch = c.patch(
            f"/api/v1/collections/{col['id']}",
            content=json.dumps({"version": col["version"], "sort_order": bad}),
            headers=hdrs,
        )
        assert r_patch.status_code == 422, r_patch.text
    r_patch_ver = c.patch(
        f"/api/v1/collections/{col['id']}",
        content=json.dumps({"version": TWO_63, "sort_order": 1}),
        headers=hdrs,
    )
    assert r_patch_ver.status_code == 422, r_patch_ver.text
    assert c.get("/api/v1/collections").status_code == 200


def test_reaudit4_m02_annotation_page_number_bounded_422(auth_client):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    lit = c.post("/api/v1/literature", json={"title": "批注溢出测试"}, headers=hdrs).json()
    rects = [{"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.1}]
    for bad in (TWO_63, HUGE_20_DIGITS, 1_000_001):
        r = c.post(
            f"/api/v1/literature/{lit['id']}/annotations",
            content=json.dumps({"page_number": bad, "rects": rects, "color": "yellow", "comment": "overflow test"}),
            headers=hdrs,
        )
        assert r.status_code == 422, f"page_number={bad} -> {r.status_code} {r.text}"
    r_ok = c.post(
        f"/api/v1/literature/{lit['id']}/annotations",
        json={"page_number": 1_000_000, "rects": rects},
        headers=hdrs,
    )
    assert r_ok.status_code == 201, r_ok.text
    assert c.get(f"/api/v1/literature/{lit['id']}/annotations").status_code == 200


def test_reaudit4_m02_version_fields_and_upload_target_version_bounded(auth_client):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    lit = c.post("/api/v1/literature", json={"title": "版本上界"}, headers=hdrs).json()
    r = c.patch(f"/api/v1/literature/{lit['id']}", content=json.dumps({"version": TWO_63, "title": "x"}), headers=hdrs)
    assert r.status_code == 422, r.text
    r_up = c.post(
        "/api/v1/literature/upload",
        files={"file": ("a.pdf", make_sample_pdf(), "application/pdf")},
        data={"target_version": str(TWO_63)},
        headers=auth_client["headers"],
    )
    assert r_up.status_code == 422, r_up.text


# ===========================================================================
# Reaudit4-Medium-03: lone UTF-16 surrogates (\uD800-\uDFFF)
# ===========================================================================


def test_reaudit4_m03_sanitizer_and_db_json_hooks_unit():
    out = _sanitize_json_value({"in\ud800put": ["bad \ud800", ("x\udfff",)], "n": float("nan")})
    json.dumps(out, ensure_ascii=False).encode("utf-8")  # must not raise
    assert not json_contains_lone_surrogate(out)

    stored = db_json_serializer({"note": "bad \ud800 value", "ok": "临江 😀"})
    loaded = json.loads(stored)
    assert loaded == {"note": "bad \\ud800 value", "ok": "临江 😀"}
    legacy = db_json_deserializer('{"note": "bad \\ud800 value", "k\\udc00": 1}')
    assert not json_contains_lone_surrogate(legacy)
    json.dumps(legacy, ensure_ascii=False).encode("utf-8")
    assert db_json_deserializer('{"emoji": "\\ud83d\\ude00"}') == {"emoji": "😀"}


def test_reaudit4_m03_validation_errors_with_surrogates_return_422_never_500(client, auth_client):
    c = auth_client["client"]
    # 1. Unauthenticated login with lone surrogate username -> 422 (handler must not explode)
    r_login = client.post(
        "/api/v1/auth/login",
        content=b'{"username": "\\ud800", "password": "WrongPassword!123"}',
        headers={"Content-Type": "application/json", "Connection": "close"},
    )
    assert r_login.status_code == 422, r_login.text
    body = _assert_utf8_json(r_login)
    assert isinstance(body["detail"], list) and body["detail"]

    # 2. Typed str/int fields on authenticated business endpoints -> 422
    hdrs = _json_headers(auth_client)
    for raw in (
        b'{"title": "Bad \\ud800 Title"}',
        b'{"title": "Ok", "year": "\\ud800"}',
        b'{"title": "Ok", "authors": ["\\udfff"]}',
        b'{"title": "Ok", "item_type": "\\ud800"}',
    ):
        r = c.post("/api/v1/literature", content=raw, headers=hdrs)
        assert r.status_code == 422, f"{raw!r} -> {r.status_code} {r.text}"
        _assert_utf8_json(r)
    assert c.get("/api/v1/literature").json()["total"] == 0


def test_reaudit4_m03_custom_metadata_surrogates_rejected_and_list_stays_200(auth_client):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    for raw in (
        b'{"title": "PoisonMetaRecord", "custom_metadata": {"note": "bad \\ud800 value"}}',
        b'{"title": "PoisonKey", "custom_metadata": {"k\\udc00": 1}}',
        b'{"title": "PoisonNested", "custom_metadata": {"a": [1, {"b": ["\\udbff"]}]}}',
    ):
        r = c.post("/api/v1/literature", content=raw, headers=hdrs)
        assert r.status_code == 422, f"{raw!r} -> {r.status_code} {r.text}"
        _assert_utf8_json(r)

    r_ok = c.post(
        "/api/v1/literature",
        content=b'{"title": "Valid", "custom_metadata": {"emoji": "\\ud83d\\ude00", "zh": "\\u5b9d\\u5b89"}}',
        headers=hdrs,
    )
    assert r_ok.status_code == 201, r_ok.text
    lit = r_ok.json()
    assert lit["custom_metadata"] == {"emoji": "😀", "zh": "临江"}

    r_patch = c.patch(
        f"/api/v1/literature/{lit['id']}",
        content=b'{"version": 1, "custom_metadata": {"note": "bad \\ud800 value"}}',
        headers=hdrs,
    )
    assert r_patch.status_code == 422, r_patch.text

    r_list = c.get("/api/v1/literature")
    assert r_list.status_code == 200, r_list.text
    assert r_list.json()["total"] == 1
    assert c.get(f"/api/v1/literature/{lit['id']}").status_code == 200


def test_reaudit4_m03_legacy_poisoned_json_row_does_not_break_list(auth_client, app_instance):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    good = c.post("/api/v1/literature", json={"title": "正常文献"}, headers=hdrs).json()
    victim = c.post("/api/v1/literature", json={"title": "历史毒化记录"}, headers=hdrs).json()

    # Raw SQL bypassing every validator: exactly what the pre-fix code committed
    dbm = app_instance.state.db
    with dbm.write_session() as db:
        db.execute(
            text("UPDATE literature SET custom_metadata = :m, authors = :a, csl_json = :j WHERE id = :i"),
            {
                "m": '{"note": "bad \\ud800 value"}',
                "a": '["\\udc00author"]',
                "j": '{"title": "x\\ud800"}',
                "i": victim["id"],
            },
        )

    r_list = c.get("/api/v1/literature")
    assert r_list.status_code == 200, r_list.text
    data = _assert_utf8_json(r_list)
    assert data["total"] == 2
    r_detail = c.get(f"/api/v1/literature/{victim['id']}")
    assert r_detail.status_code == 200, r_detail.text
    assert r_detail.json()["custom_metadata"] == {"note": "bad \\ud800 value"}
    assert c.get(f"/api/v1/literature/{good['id']}").status_code == 200


def test_reaudit4_m03_csl_json_with_surrogates_returns_400(auth_client):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    payloads = [
        '[{"id": "csl1", "title": "Surrogate \\ud800 Title"}]',
        '[{"id": "csl2", "title": "Ok", "author": [{"family": "\\udfff", "given": "A"}]}]',
        '{"id": "csl3", "title": "Ok", "x-custom\\ud800": 1}',
    ]
    for content in payloads:
        r_txt = c.post(
            "/api/v1/literature/import/bibliography",
            json={"content": content, "format": "csl_json"},
            headers=hdrs,
        )
        assert r_txt.status_code == 400, f"{content} -> {r_txt.status_code} {r_txt.text}"
        assert r_txt.json()["error"]["code"] == "INVALID_CSL_JSON"

        r_file = c.post(
            "/api/v1/literature/import/bibliography/file",
            files={"file": ("bad.json", content.encode("utf-8"), "application/json")},
            data={"format": "csl_json"},
            headers=auth_client["headers"],
        )
        assert r_file.status_code == 400, f"{content} -> {r_file.status_code} {r_file.text}"
        assert r_file.json()["error"]["code"] == "INVALID_CSL_JSON"

    # Auto-detect path as well
    r_auto = c.post(
        "/api/v1/literature/import/bibliography/file",
        files={"file": ("auto.json", payloads[0].encode("utf-8"), "application/json")},
        headers=auth_client["headers"],
    )
    assert r_auto.status_code == 400, r_auto.text

    # Valid astral char via surrogate PAIR is still accepted
    r_ok = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": '[{"id": "ok", "title": "Emoji \\ud83d\\ude00 \\u5b9d\\u5b89"}]', "format": "csl_json"},
        headers=hdrs,
    )
    assert r_ok.status_code in (200, 201), r_ok.text

    r_list = c.get("/api/v1/literature")
    assert r_list.status_code == 200
    titles = [i["title"] for i in r_list.json()["items"]]
    assert titles == ["Emoji 😀 临江"]


def test_reaudit4_m03_utf7_snapshot_surrogates_replaced_not_500(auth_client, app_instance, monkeypatch):
    c = auth_client["client"]
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)
    page = (
        b'<html><head><title>T+2AA-itle</title><meta name="author" content="A+2AA-uthor">'
        b"</head><body><article><p>Body +2AA- text</p></article></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=page, headers={"Content-Type": "text/html; charset=utf-7"})

    app_instance.state.web_snapshot_transport = httpx.MockTransport(handler)
    try:
        resp = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://93.184.216.34/utf7"},
            headers=auth_client["headers"],
        )
        assert resp.status_code == 201, resp.text
        lit = _assert_utf8_json(resp)
        assert "\ufffd" in lit["title"]
    finally:
        app_instance.state.web_snapshot_transport = None
    assert c.get("/api/v1/literature").status_code == 200
