"""Regression tests covering all Phase 1 second-reaudit findings (Reaudit2-Medium-01~02, Reaudit2-Low-01~02)."""

from __future__ import annotations

import io
import json
import socket
import struct
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.main import create_app
from app.services.storage import _rebuild_clean_raster
from tests.conftest import STRONG_PASSWORD, make_sample_pdf


def _blob_files(settings: Settings) -> list[Path]:
    blobs_root = settings.resolved_data_dir / "blobs"
    if not blobs_root.exists():
        return []
    return [p for p in blobs_root.rglob("*") if p.is_file()]


def _make_colored_jpeg(rgb: tuple[int, int, int], size: tuple[int, int] = (16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _make_valid_bmp(rgb: tuple[int, int, int] = (40, 120, 200), size: tuple[int, int] = (24, 24)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="BMP")
    return buf.getvalue()


def _make_16bit_gradient_image(mode: str = "I;16") -> Image.Image:
    """Create 256x16 16-bit grayscale gradient where x=0..255 maps linearly to 0..65535 (x*257)."""
    vals = [x * 257 for _ in range(16) for x in range(256)]
    if mode == "I;16B":
        raw = struct.pack(">" + "H" * len(vals), *vals)
        return Image.frombytes("I;16B", (256, 16), raw)
    if mode == "I":
        im = Image.new("I", (256, 16))
        im.putdata(vals)
        return im
    raw = struct.pack("<" + "H" * len(vals), *vals)
    return Image.frombytes("I;16", (256, 16), raw)


def _make_animated_gif(size: tuple[int, int], n_frames: int, comment: bytes | None = None) -> bytes:
    """Build a genuine n_frames animated GIF (alternating palette pixels so Pillow does not coalesce frames)."""
    f_even = Image.new("P", size, 0)
    f_even.putpalette([255, 0, 0, 0, 0, 255] + [0] * 762)
    f_odd = Image.new("P", size, 1)
    f_odd.putpalette([255, 0, 0, 0, 0, 255] + [0] * 762)
    frames = [f_even if i % 2 == 0 else f_odd for i in range(n_frames)]
    buf = io.BytesIO()
    kwargs: dict[str, object] = {
        "format": "GIF",
        "save_all": True,
        "append_images": frames[1:],
        "duration": 20,
        "loop": 0,
        "optimize": False,
    }
    if comment is not None:
        kwargs["comment"] = comment
    frames[0].save(buf, **kwargs)
    return buf.getvalue()


def _fake_public_dns(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


# ---------------------------------------------------------------------------
# Reaudit2-Medium-01: Web snapshot multi-image placeholder collision, unlocalized src strip, .bmp support
# ---------------------------------------------------------------------------


def test_reaudit2_m01_a_12_images_no_prefix_collision_all_downloadable(
    auth_client, app_instance, test_settings, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)

    # 12 distinct JPEGs with distinct red channel values to prove exact per-image mapping
    jpegs = {i: _make_colored_jpeg(((i * 20) % 256, 40, 180)) for i in range(12)}
    img_tags_html = "\n".join(f'<img src="/imgs/pic_{i}.jpg" alt="图{i}" />' for i in range(12))
    html_page = f"<html><head><title>12图政务长文测试</title></head><body><article>{img_tags_html}</article></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/article-12-imgs":
            return httpx.Response(200, text=html_page, headers={"Content-Type": "text/html; charset=utf-8"})
        if request.url.path.startswith("/imgs/pic_") and request.url.path.endswith(".jpg"):
            idx = int(request.url.path.removeprefix("/imgs/pic_").removesuffix(".jpg"))
            return httpx.Response(200, content=jpegs[idx], headers={"Content-Type": "image/jpeg"})
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(handler)
    try:
        resp = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://gov-long.example.org/article-12-imgs", "localize_images": True},
            headers=hdrs,
        )
        assert resp.status_code == 201, resp.text
        lit = resp.json()
        lit_id = lit["id"]
        assert [f["role"] for f in lit["files"]].count("snapshot_image") == 12
        assert len(_blob_files(test_settings)) == 13  # 12 images + 1 snapshot.html

        r_html = c.get(f"/api/v1/literature/{lit_id}/snapshot", params={"format": "html"})
        assert r_html.status_code == 200
        assert "local-snapshot.invalid" not in r_html.text
        # Ensure Medium-02 sandbox CSP remains intact
        csp = r_html.headers["content-security-policy"].lower()
        assert "sandbox allow-same-origin" in csp
        assert "allow-scripts" not in csp
        assert "script-src 'none'" in csp

        soup = BeautifulSoup(r_html.text, "html.parser")
        imgs = soup.find_all("img")
        assert len(imgs) == 12
        seen_srcs: set[str] = set()
        for idx, img_tag in enumerate(imgs):
            src = img_tag.get("src")
            assert isinstance(src, str) and src.startswith(f"/api/v1/literature/{lit_id}/files/"), (
                f"img[{idx}] has invalid src={src!r}"
            )
            assert src not in seen_srcs, f"Duplicate src for img[{idx}]: {src}"
            seen_srcs.add(src)
            # Actually download every single image (especially img[1], img[10], img[11])
            dl = c.get(src)
            assert dl.status_code == 200, f"img[{idx}] download failed: {src} -> {dl.status_code}"
            assert dl.content.startswith(b"\xff\xd8\xff")
            with Image.open(io.BytesIO(dl.content)) as im:
                assert im.format == "JPEG"
                expected_r = (idx * 20) % 256
                actual_r = im.getpixel((8, 8))[0]
                assert abs(actual_r - expected_r) <= 10, (
                    f"img[{idx}] pixel mismatch (cross-wired?): expected R~{expected_r}, got {actual_r}"
                )
    finally:
        app_instance.state.web_snapshot_transport = None


def test_reaudit2_m01_b_corrupt_11th_image_stripped_and_others_ok(
    auth_client, app_instance, test_settings, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)

    valid_jpg = _make_colored_jpeg((30, 140, 220))
    corrupt_png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDRcorrupt_11th_image"
    img_tags_html = "\n".join(
        f'<img src="/imgs/{"corrupt_10.png" if i == 10 else f"ok_{i}.jpg"}" alt="图{i}" />'
        for i in range(11)
    )
    html_page = f"<html><head><title>第11图损坏降级测试</title></head><body><article>{img_tags_html}</article></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/article-corrupt-10":
            return httpx.Response(200, text=html_page, headers={"Content-Type": "text/html; charset=utf-8"})
        if request.url.path == "/imgs/corrupt_10.png":
            return httpx.Response(200, content=corrupt_png, headers={"Content-Type": "image/png"})
        if request.url.path.startswith("/imgs/ok_"):
            return httpx.Response(200, content=valid_jpg, headers={"Content-Type": "image/jpeg"})
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(handler)
    try:
        resp = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://gov-long.example.org/article-corrupt-10", "localize_images": True},
            headers=hdrs,
        )
        assert resp.status_code == 201, resp.text
        lit = resp.json()
        lit_id = lit["id"]
        assert [f["role"] for f in lit["files"]].count("snapshot_image") == 10
        assert len(_blob_files(test_settings)) == 11  # 10 ok images + 1 snapshot.html, zero orphans

        r_html = c.get(f"/api/v1/literature/{lit_id}/snapshot", params={"format": "html"})
        assert r_html.status_code == 200
        assert "local-snapshot.invalid" not in r_html.text

        soup = BeautifulSoup(r_html.text, "html.parser")
        imgs = soup.find_all("img")
        assert len(imgs) == 11
        # img[10] (11th image, corrupt PNG) MUST have src completely stripped
        assert imgs[10].get("src") is None, f"Corrupt img[10] retained src={imgs[10].get('src')!r}"
        # img[0..9] all valid & return 200
        for idx in range(10):
            src = imgs[idx].get("src")
            assert isinstance(src, str) and src.startswith(f"/api/v1/literature/{lit_id}/files/")
            assert c.get(src).status_code == 200
    finally:
        app_instance.state.web_snapshot_transport = None


def test_reaudit2_m01_c_over_quota_unlocalized_and_non_image_strip_src(
    auth_client, app_instance, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)

    valid_jpg = _make_colored_jpeg((100, 150, 200))
    svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>'
    pdf_bytes = make_sample_pdf()

    # 1. 22 images (default quota=20): #21 relative, #22 external -> both MUST have src stripped
    tags_22 = [f'<img src="/imgs/ok_{i}.jpg" alt="ok{i}" />' for i in range(20)]
    tags_22.append('<img src="/relative/unlocalized_21.jpg" alt="over21" />')
    tags_22.append('<img src="https://cdn.external.example.org/ext_22.jpg" alt="over22" />')
    html_22 = f"<html><head><title>超配额22图测试</title></head><body><article>{''.join(tags_22)}</article></body></html>"

    # 2. Non-image resources (PDF, SVG, HTML) inside <img> -> src MUST be stripped
    html_non_img = (
        "<html><head><title>非图片子资源测试</title></head><body><article>"
        '<img src="/nonimg/doc.pdf" alt="pdf" />'
        '<img src="/nonimg/vec.svg" alt="svg" />'
        '<img src="/nonimg/page.html" alt="html" />'
        '<img src="/imgs/ok_0.jpg" alt="real" />'
        "</article></body></html>"
    )

    # 3. localize_images=False with relative internal & external URLs -> ALL src MUST be stripped
    html_no_loc = (
        "<html><head><title>关闭本地化测试</title></head><body><article>"
        '<img src="/api/v1/system/health" alt="internal" />'
        '<img src="https://tracker.example.org/pixel.jpg" alt="ext" />'
        "</article></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/article-22":
            return httpx.Response(200, text=html_22, headers={"Content-Type": "text/html; charset=utf-8"})
        if p == "/article-non-img":
            return httpx.Response(200, text=html_non_img, headers={"Content-Type": "text/html; charset=utf-8"})
        if p == "/article-no-loc":
            return httpx.Response(200, text=html_no_loc, headers={"Content-Type": "text/html; charset=utf-8"})
        if p.startswith("/imgs/ok_"):
            return httpx.Response(200, content=valid_jpg, headers={"Content-Type": "image/jpeg"})
        if p == "/nonimg/doc.pdf":
            return httpx.Response(200, content=pdf_bytes, headers={"Content-Type": "application/pdf"})
        if p == "/nonimg/vec.svg":
            return httpx.Response(200, content=svg_bytes, headers={"Content-Type": "image/svg+xml"})
        if p == "/nonimg/page.html":
            return httpx.Response(200, text="<html>not image</html>", headers={"Content-Type": "text/html"})
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(handler)
    try:
        # Case 1: 22 images (quota 20)
        r1 = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://quota.example.org/article-22", "localize_images": True},
            headers=hdrs,
        )
        assert r1.status_code == 201, r1.text
        lit1 = r1.json()
        assert [f["role"] for f in lit1["files"]].count("snapshot_image") == 20
        html1 = c.get(f"/api/v1/literature/{lit1['id']}/snapshot", params={"format": "html"}).text
        assert "/relative/unlocalized_21.jpg" not in html1
        assert "cdn.external.example.org" not in html1
        imgs1 = BeautifulSoup(html1, "html.parser").find_all("img")
        assert len(imgs1) == 22
        for i in range(20):
            assert str(imgs1[i].get("src") or "").startswith(f"/api/v1/literature/{lit1['id']}/files/")
        assert imgs1[20].get("src") is None
        assert imgs1[21].get("src") is None

        # Case 2: Non-image responses (PDF, SVG, HTML) stripped, valid JPEG kept
        r2 = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://quota.example.org/article-non-img", "localize_images": True},
            headers=hdrs,
        )
        assert r2.status_code == 201, r2.text
        lit2 = r2.json()
        assert [f["role"] for f in lit2["files"]].count("snapshot_image") == 1
        html2 = c.get(f"/api/v1/literature/{lit2['id']}/snapshot", params={"format": "html"}).text
        imgs2 = BeautifulSoup(html2, "html.parser").find_all("img")
        assert imgs2[0].get("src") is None
        assert imgs2[1].get("src") is None
        assert imgs2[2].get("src") is None
        assert str(imgs2[3].get("src") or "").startswith(f"/api/v1/literature/{lit2['id']}/files/")

        # Case 3: localize_images=False strips all src attributes
        r3 = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://quota.example.org/article-no-loc", "localize_images": False},
            headers=hdrs,
        )
        assert r3.status_code == 201, r3.text
        lit3 = r3.json()
        assert [f["role"] for f in lit3["files"]].count("snapshot_image") == 0
        html3 = c.get(f"/api/v1/literature/{lit3['id']}/snapshot", params={"format": "html"}).text
        assert "/api/v1/system/health" not in html3
        assert "tracker.example.org" not in html3
        imgs3 = BeautifulSoup(html3, "html.parser").find_all("img")
        assert all(img.get("src") is None for img in imgs3)
    finally:
        app_instance.state.web_snapshot_transport = None


def test_reaudit2_m01_d_bmp_subimage_localized_and_downloadable(
    auth_client, app_instance, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)

    bmp_bytes = _make_valid_bmp((25, 160, 90), (32, 24))
    html_bmp = (
        "<html><head><title>BMP图表网页快照测试</title></head><body><article>"
        '<img src="/chart.bmp" alt="BMP统计图" />'
        '<img src="/render?fmt=bmp" alt="无后缀BMP" />'
        "</article></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/bmp-article":
            return httpx.Response(200, text=html_bmp, headers={"Content-Type": "text/html; charset=utf-8"})
        if request.url.path in ("/chart.bmp", "/render"):
            return httpx.Response(200, content=bmp_bytes, headers={"Content-Type": "image/bmp"})
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(handler)
    try:
        resp = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://charts.example.org/bmp-article", "localize_images": True},
            headers=hdrs,
        )
        assert resp.status_code == 201, resp.text
        lit = resp.json()
        lit_id = lit["id"]
        bmp_assets = [f for f in lit["files"] if f["role"] == "snapshot_image"]
        assert len(bmp_assets) == 2
        assert all(a["mime_type"] == "image/bmp" for a in bmp_assets)

        r_html = c.get(f"/api/v1/literature/{lit_id}/snapshot", params={"format": "html"})
        assert r_html.status_code == 200
        imgs = BeautifulSoup(r_html.text, "html.parser").find_all("img")
        assert len(imgs) == 2
        for img_tag in imgs:
            src = img_tag.get("src")
            assert isinstance(src, str) and src.startswith(f"/api/v1/literature/{lit_id}/files/")
            dl = c.get(src)
            assert dl.status_code == 200
            assert dl.headers["content-type"].startswith("image/bmp")
            assert dl.content.startswith(b"BM")
            with Image.open(io.BytesIO(dl.content)) as im:
                assert im.format == "BMP"
                assert im.size == (32, 24)
    finally:
        app_instance.state.web_snapshot_transport = None


def test_reaudit2_m01_boundary_100_images_no_prefix_collision(tmp_path: Path, monkeypatch):
    """Boundary test at max quota (100 images): idx=1..9 MUST NOT corrupt idx=10..99."""
    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)

    settings = Settings(
        env="test",
        host="127.0.0.1",
        port=8765,
        data_dir=tmp_path / "data_100",
        secret_key="",
        cookie_secure=False,
        web_snapshot_max_images=100,
        task_workers=2,
    )
    app = create_app(settings)

    # Pre-generate 100 tiny distinct JPEGs (2x2 pixels, fast to encode/decode)
    jpegs = {i: _make_colored_jpeg(((i * 2) % 256, (i * 5) % 256, 128), size=(4, 4)) for i in range(100)}
    img_tags = "".join(f'<img src="/i/{i}.jpg" alt="p{i}" />' for i in range(100))
    html_100 = f"<html><head><title>百图边界无串扰测试</title></head><body><article>{img_tags}</article></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/100-imgs":
            return httpx.Response(200, text=html_100, headers={"Content-Type": "text/html; charset=utf-8"})
        if request.url.path.startswith("/i/") and request.url.path.endswith(".jpg"):
            idx = int(request.url.path.removeprefix("/i/").removesuffix(".jpg"))
            return httpx.Response(200, content=jpegs[idx], headers={"Content-Type": "image/jpeg"})
        return httpx.Response(404)

    app.state.web_snapshot_transport = httpx.MockTransport(handler)
    with TestClient(app) as c:
        setup_r = c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        )
        assert setup_r.status_code == 201
        hdrs = {"X-CSRF-Token": setup_r.json()["csrf_token"], "Origin": "http://127.0.0.1:8765"}

        r = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://hundred.example.org/100-imgs", "localize_images": True},
            headers=hdrs,
        )
        assert r.status_code == 201, r.text
        lit = r.json()
        lit_id = lit["id"]
        assert [f["role"] for f in lit["files"]].count("snapshot_image") == 100

        r_html = c.get(f"/api/v1/literature/{lit_id}/snapshot", params={"format": "html"})
        assert r_html.status_code == 200
        assert "local-snapshot.invalid" not in r_html.text
        imgs = BeautifulSoup(r_html.text, "html.parser").find_all("img")
        assert len(imgs) == 100
        srcs = [img.get("src") for img in imgs]
        assert len(set(srcs)) == 100
        # Verify all prefix-collision-prone indices (1..9, 10..19, 20..29, 90..99) download cleanly
        for check_idx in (0, 1, 2, 9, 10, 11, 19, 20, 21, 55, 90, 99):
            src = srcs[check_idx]
            assert isinstance(src, str) and src.startswith(f"/api/v1/literature/{lit_id}/files/")
            dl = c.get(src)
            assert dl.status_code == 200, f"idx={check_idx} failed with {dl.status_code}"
            assert dl.content.startswith(b"\xff\xd8\xff")


# ---------------------------------------------------------------------------
# Reaudit2-Medium-02: 16-bit grayscale TIFF/PNG fidelity + pixel bomb (85.5MP & multi-frame)
# ---------------------------------------------------------------------------


def test_reaudit2_m02_ab_16bit_grayscale_tiff_and_png_pixel_fidelity_and_exif_strip(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    im16 = _make_16bit_gradient_image("I;16")
    exif = im16.getexif()
    exif[0x010F] = "ArchivalScannerMake"
    exif[0x0110] = "ArchivalScanner-16Bit"

    # M02-A: 16-bit grayscale gradient TIFF (mode="I;16")
    tiff_buf = io.BytesIO()
    im16.save(tiff_buf, format="TIFF", exif=exif.tobytes())
    r_tiff = c.post(
        "/api/v1/literature/upload",
        files={"file": ("scan16_tiff.tiff", tiff_buf.getvalue(), "image/tiff")},
        headers=hdrs,
    )
    assert r_tiff.status_code == 201, r_tiff.text
    tiff_lit = r_tiff.json()
    tiff_file = tiff_lit["files"][0]
    assert tiff_file["mime_type"] == "image/tiff"
    dl_tiff = c.get(f"/api/v1/literature/{tiff_lit['id']}/files/{tiff_file['id']}")
    assert dl_tiff.status_code == 200
    assert dl_tiff.headers["content-type"].startswith("image/tiff")
    assert dl_tiff.content.startswith((b"II*\x00", b"MM\x00*"))
    assert b"ArchivalScannerMake" not in dl_tiff.content
    with Image.open(io.BytesIO(dl_tiff.content)) as im:
        assert im.format == "TIFF"
        sensitive_tags = {271, 272, 305, 306, 315, 34665, 34853}
        assert sensitive_tags.isdisjoint(set(im.tag_v2.keys()))
        assert im.mode == "I;16"
        p0, p10, p128, p255 = (
            im.getpixel((0, 0)),
            im.getpixel((10, 0)),
            im.getpixel((128, 0)),
            im.getpixel((255, 0)),
        )
        assert p10 == 2570 and p128 == 32896
        assert p0 < p10 < p128 < p255

    # M02-B: 16-bit grayscale gradient PNG (mode="I;16")
    png_buf = io.BytesIO()
    im16.save(png_buf, format="PNG", exif=exif.tobytes())
    r_png = c.post(
        "/api/v1/literature/upload",
        files={"file": ("scan16_png.png", png_buf.getvalue(), "image/png")},
        headers=hdrs,
    )
    assert r_png.status_code == 201, r_png.text
    png_lit = r_png.json()
    png_file = png_lit["files"][0]
    assert png_file["mime_type"] == "image/png"
    dl_png = c.get(f"/api/v1/literature/{png_lit['id']}/files/{png_file['id']}")
    assert dl_png.status_code == 200
    assert dl_png.headers["content-type"].startswith("image/png")
    assert dl_png.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"ArchivalScannerMake" not in dl_png.content
    with Image.open(io.BytesIO(dl_png.content)) as im:
        assert im.format == "PNG"
        assert len(im.getexif()) == 0
        assert im.mode == "I;16"
        p0, p10, p128, p255 = (
            im.getpixel((0, 0)),
            im.getpixel((10, 0)),
            im.getpixel((128, 0)),
            im.getpixel((255, 0)),
        )
        assert p10 == 2570 and p128 == 32896
        assert p0 < p10 < p128 < p255

    # Big-endian 16-bit TIFF (I;16B) and floating-point TIFF (F) also preserve gradient without clamping
    im16b = _make_16bit_gradient_image("I;16B")
    tiff_be_buf = io.BytesIO()
    im16b.save(tiff_be_buf, format="TIFF")
    r_be = c.post(
        "/api/v1/literature/upload",
        files={"file": ("scan16_be.tiff", tiff_be_buf.getvalue(), "image/tiff")},
        data={"on_duplicate": "keep_both"},
        headers=hdrs,
    )
    assert r_be.status_code == 201, r_be.text
    dl_be = c.get(f"/api/v1/literature/{r_be.json()['id']}/files/{r_be.json()['files'][0]['id']}")
    with Image.open(io.BytesIO(dl_be.content)) as im:
        assert im.getpixel((10, 0)) == 2570
        assert im.getpixel((128, 0)) == 32896

    im_f = Image.new("F", (256, 8))
    im_f.putdata([x / 255.0 for _ in range(8) for x in range(256)])
    tiff_f_buf = io.BytesIO()
    im_f.save(tiff_f_buf, format="TIFF", exif=exif.tobytes())
    r_f = c.post(
        "/api/v1/literature/upload",
        files={"file": ("scan_float.tiff", tiff_f_buf.getvalue(), "image/tiff")},
        headers=hdrs,
    )
    assert r_f.status_code == 201, r_f.text
    dl_f = c.get(f"/api/v1/literature/{r_f.json()['id']}/files/{r_f.json()['files'][0]['id']}")
    assert b"ArchivalScannerMake" not in dl_f.content
    with Image.open(io.BytesIO(dl_f.content)) as im:
        assert im.mode == "F"
        assert 0.03 < im.getpixel((10, 0)) < 0.05
        assert 0.49 < im.getpixel((128, 0)) < 0.51

    # Direct helper safety: converting I;16 or F to L/RGB via _rebuild_clean_raster scales linearly (never white)
    clean_rgb = _rebuild_clean_raster(im16, "RGB")
    assert clean_rgb.getpixel((10, 0)) == (10, 10, 10)
    assert clean_rgb.getpixel((128, 0)) == (128, 128, 128)
    clean_f_l = _rebuild_clean_raster(im_f, "L")
    assert 9 <= clean_f_l.getpixel((10, 0)) <= 11
    assert 127 <= clean_f_l.getpixel((128, 0)) <= 129


def test_reaudit2_m02_c_pixel_bomb_85mp_and_animated_cumulative_pixels_rejected(
    auth_client, test_settings
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # M02-C: 9500x9000 (85.5MP > 80MP, within Pillow's warning-only 80MP~160MP window) -> 400 INVALID_IMAGE
    big_png_buf = io.BytesIO()
    Image.new("L", (9500, 9000), 0).save(big_png_buf, format="PNG")
    big_png_bytes = big_png_buf.getvalue()
    assert len(big_png_bytes) < 200 * 1024  # Highly compressible (~83KB)

    r_big = c.post(
        "/api/v1/literature/upload",
        files={"file": ("85mp.png", big_png_bytes, "image/png")},
        headers=hdrs,
    )
    assert r_big.status_code == 400, f"Expected 400 for 85.5MP bomb, got {r_big.status_code}: {r_big.text}"
    assert r_big.json()["error"]["code"] == "INVALID_IMAGE"
    assert len(_blob_files(test_settings)) == 0

    # Animated GIF cumulative pixel bomb: 500 frames x 500x500 = 125MP (> 100MP cap, <= 500 frames) -> 400
    bomb_gif = _make_animated_gif((500, 500), 500)
    with Image.open(io.BytesIO(bomb_gif)) as check_gif:
        assert getattr(check_gif, "n_frames", 1) == 500
    r_gif_bomb = c.post(
        "/api/v1/literature/upload",
        files={"file": ("500frames_bomb.gif", bomb_gif, "image/gif")},
        headers=hdrs,
    )
    assert r_gif_bomb.status_code == 400, f"Expected 400 for animated GIF bomb, got {r_gif_bomb.status_code}: {r_gif_bomb.text}"
    assert r_gif_bomb.json()["error"]["code"] == "INVALID_IMAGE"
    assert len(_blob_files(test_settings)) == 0

    # Animated WebP cumulative pixel bomb: 6 frames x 4500x4500 = 121.5MP (> 100MP cap) -> 400
    wf0 = Image.new("RGB", (4500, 4500), (10, 20, 30))
    wf1 = Image.new("RGB", (4500, 4500), (40, 50, 60))
    webp_bomb_buf = io.BytesIO()
    wf0.save(
        webp_bomb_buf,
        format="WEBP",
        save_all=True,
        append_images=[wf1, wf0, wf1, wf0, wf1],
        duration=50,
        loop=0,
        lossless=False,
        method=0,
        quality=1,
    )
    with Image.open(io.BytesIO(webp_bomb_buf.getvalue())) as check_webp:
        assert getattr(check_webp, "n_frames", 1) == 6
    r_webp_bomb = c.post(
        "/api/v1/literature/upload",
        files={"file": ("animated_bomb.webp", webp_bomb_buf.getvalue(), "image/webp")},
        headers=hdrs,
    )
    assert r_webp_bomb.status_code == 400, (
        f"Expected 400 for animated WebP bomb, got {r_webp_bomb.status_code}: {r_webp_bomb.text}"
    )
    assert r_webp_bomb.json()["error"]["code"] == "INVALID_IMAGE"
    assert len(_blob_files(test_settings)) == 0

    # Normal small 3-frame animated GIF still uploads cleanly & preserves all 3 frames (Reaudit-Medium-03 intact)
    ok_gif = _make_animated_gif((32, 32), 3, comment=b"StripMeComment")
    r_ok_gif = c.post(
        "/api/v1/literature/upload",
        files={"file": ("ok_3frames.gif", ok_gif, "image/gif")},
        headers=hdrs,
    )
    assert r_ok_gif.status_code == 201, r_ok_gif.text
    gif_lit = r_ok_gif.json()
    dl_gif = c.get(f"/api/v1/literature/{gif_lit['id']}/files/{gif_lit['files'][0]['id']}")
    assert dl_gif.status_code == 200
    assert b"StripMeComment" not in dl_gif.content
    with Image.open(io.BytesIO(dl_gif.content)) as im:
        assert im.format == "GIF"
        assert getattr(im, "n_frames", 1) == 3


# ---------------------------------------------------------------------------
# Reaudit2-Low-01: Upload item_type enum constraint & field strip/min_length alignment
# ---------------------------------------------------------------------------


def test_reaudit2_l01_upload_item_type_enum_and_field_strip_min_length(
    auth_client, test_settings, tmp_path: Path
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. Invalid item_type on /upload -> 422 (NOT 201) and zero orphan blobs
    r_bad_type = c.post(
        "/api/v1/literature/upload",
        files={"file": ("paper.pdf", make_sample_pdf(), "application/pdf")},
        data={"item_type": "arbitrary_invalid_type"},
        headers=hdrs,
    )
    assert r_bad_type.status_code == 422, f"Expected 422, got {r_bad_type.status_code}: {r_bad_type.text}"
    assert len(_blob_files(test_settings)) == 0

    # Valid item_type on /upload -> 201
    r_ok_type = c.post(
        "/api/v1/literature/upload",
        files={"file": ("policy.pdf", make_sample_pdf(), "application/pdf")},
        data={"item_type": "policy_doc"},
        headers=hdrs,
    )
    assert r_ok_type.status_code == 201, r_ok_type.text
    lit_id = r_ok_type.json()["id"]
    assert r_ok_type.json()["item_type"] == "policy_doc"

    # 2. NoteCreate.content & NoteUpdate.content: whitespace-only -> 422, surrounding spaces stripped
    r_note_ws = c.post(
        f"/api/v1/literature/{lit_id}/notes",
        json={"title": "笔记", "content": "   \t\n  "},
        headers=hdrs,
    )
    assert r_note_ws.status_code == 422, r_note_ws.text

    r_note_ok = c.post(
        f"/api/v1/literature/{lit_id}/notes",
        json={"title": "笔记", "content": "  核心论点摘录  "},
        headers=hdrs,
    )
    assert r_note_ok.status_code == 201, r_note_ok.text
    note = r_note_ok.json()
    assert note["content"] == "核心论点摘录"

    r_note_upd_ws = c.patch(
        f"/api/v1/notes/{note['id']}",
        json={"version": note["version"], "content": "  \n\t "},
        headers=hdrs,
    )
    assert r_note_upd_ws.status_code == 422, r_note_upd_ws.text

    r_note_upd_ok = c.patch(
        f"/api/v1/notes/{note['id']}",
        json={"version": note["version"], "content": "  更新后的有效内容  "},
        headers=hdrs,
    )
    assert r_note_upd_ok.status_code == 200, r_note_upd_ok.text
    assert r_note_upd_ok.json()["content"] == "更新后的有效内容"

    # 3. AnnotationUpdate.rects: empty list [] -> 422, valid rect -> 200
    r_ann = c.post(
        f"/api/v1/literature/{lit_id}/annotations",
        json={
            "page_number": 1,
            "rects": [{"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.05}],
            "quoted_text": "摘录",
        },
        headers=hdrs,
    )
    assert r_ann.status_code == 201, r_ann.text
    ann = r_ann.json()

    r_ann_empty_rects = c.patch(
        f"/api/v1/annotations/{ann['id']}",
        json={"version": ann["version"], "rects": []},
        headers=hdrs,
    )
    assert r_ann_empty_rects.status_code == 422, r_ann_empty_rects.text

    r_ann_ok = c.patch(
        f"/api/v1/annotations/{ann['id']}",
        json={
            "version": ann["version"],
            "rects": [{"x": 0.2, "y": 0.3, "width": 0.4, "height": 0.05}],
        },
        headers=hdrs,
    )
    assert r_ann_ok.status_code == 200, r_ann_ok.text
    assert len(r_ann_ok.json()["rects"]) == 1

    # 4. CreateApiTokenRequest.name: whitespace-only -> 422, surrounding spaces stripped
    r_tok_ws = c.post(
        "/api/v1/auth/tokens",
        json={"name": "   \t  ", "actor_label": "agent", "scopes": ["read"]},
        headers=hdrs,
    )
    assert r_tok_ws.status_code == 422, r_tok_ws.text

    r_tok_ok = c.post(
        "/api/v1/auth/tokens",
        json={"name": "  构建工具 Agent Read Token  ", "actor_label": "agent", "scopes": ["read"]},
        headers=hdrs,
    )
    assert r_tok_ok.status_code == 201, r_tok_ok.text
    assert r_tok_ok.json()["name"] == "构建工具 Agent Read Token"

    # 5. SetupRequest.display_name on fresh isolated instance: whitespace-only -> 422, valid trimmed
    fresh_settings = Settings(
        env="test",
        host="127.0.0.1",
        port=8765,
        data_dir=tmp_path / "fresh_setup",
        secret_key="",
        cookie_secure=False,
        task_workers=1,
    )
    with TestClient(create_app(fresh_settings)) as fresh_c:
        r_setup_ws = fresh_c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "   \t\n ", "password": STRONG_PASSWORD},
        )
        assert r_setup_ws.status_code == 422, r_setup_ws.text

        r_setup_ok = fresh_c.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "  Li Minghua  ", "password": STRONG_PASSWORD},
        )
        assert r_setup_ok.status_code == 201, r_setup_ok.text
        assert r_setup_ok.json()["display_name"] == "Li Minghua"


# ---------------------------------------------------------------------------
# Reaudit2-Low-02: parse_csl_json accessed date + issued.literal fallback + round-trip
# ---------------------------------------------------------------------------


def test_reaudit2_l02_csl_json_accessed_date_issued_literal_and_roundtrip(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. Standard CSL-JSON with accessed.date-parts [[2024, 5, 20]] & issued.literal "2024"
    csl_entries = [
        {
            "type": "webpage",
            "title": "临江区涉企网络生态治理电子文献引用测试",
            "author": [{"literal": "临江市临江区数据局"}],
            "URL": "https://baoan.example.gov.cn/notice/2024",
            "issued": {"literal": "2024"},
            "accessed": {"date-parts": [[2024, 5, 20]]},
        },
        {
            "type": "report",
            "title": "电子文献 raw 引用日期与年月 literal 回退测试",
            "author": [{"literal": "调研课题组"}],
            "issued": {"literal": "2023-09"},
            "accessed": {"raw": "2024/6/5"},
        },
        {
            "type": "article-journal",
            "title": "中文 literal 年份与字符串 accessed 测试",
            "author": [{"literal": "李明华"}],
            "issued": {"literal": "2025年3月"},
            "accessed": "2025-04-08",
        },
    ]
    r_imp = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": json.dumps(csl_entries, ensure_ascii=False), "format": "csl_json"},
        headers=hdrs,
    )
    assert r_imp.status_code == 200, r_imp.text
    ids = r_imp.json()["imported_ids"]
    assert len(ids) == 3

    lit0 = c.get(f"/api/v1/literature/{ids[0]}").json()
    assert lit0["year"] == 2024
    assert lit0["accessed_date"] == "2024-05-20"
    assert lit0["csl_json"]["accessed"] == {"date-parts": [[2024, 5, 20]]}

    lit1 = c.get(f"/api/v1/literature/{ids[1]}").json()
    assert lit1["year"] == 2023
    assert lit1["accessed_date"] == "2024-06-05"

    lit2 = c.get(f"/api/v1/literature/{ids[2]}").json()
    assert lit2["year"] == 2025
    assert lit2["accessed_date"] == "2025-04-08"

    # 2. Export (lit0["csl_json"]) -> re-import round-trip preserves accessed_date & year losslessly
    exported_csl = lit0["csl_json"]
    r_rt = c.post(
        "/api/v1/literature/import/bibliography",
        json={
            "content": json.dumps(exported_csl, ensure_ascii=False),
            "format": "csl_json",
            "on_duplicate": "keep_both",
        },
        headers=hdrs,
    )
    assert r_rt.status_code == 200, r_rt.text
    rt_id = r_rt.json()["imported_ids"][0]
    lit_rt = c.get(f"/api/v1/literature/{rt_id}").json()
    assert lit_rt["accessed_date"] == "2024-05-20"
    assert lit_rt["year"] == 2024
    assert lit_rt["csl_json"]["accessed"] == {"date-parts": [[2024, 5, 20]]}

    # 3. Invalid accessed / issued.literal types -> 400 INVALID_CSL_JSON (NEVER 500)
    for bad_item in (
        {"title": "Bad Accessed Int", "type": "webpage", "accessed": 12345},
        {"title": "Bad Accessed Bool", "type": "webpage", "accessed": True},
        {"title": "Bad Accessed Parts", "type": "webpage", "accessed": {"date-parts": "2024-05-20"}},
        {"title": "Bad Accessed Month", "type": "webpage", "accessed": {"date-parts": [[2024, 13, 1]]}},
        {"title": "Bad Accessed Raw", "type": "webpage", "accessed": {"raw": False}},
        {"title": "Bad Issued Literal", "type": "webpage", "issued": {"literal": True}},
    ):
        r_bad = c.post(
            "/api/v1/literature/import/bibliography",
            json={"content": json.dumps(bad_item), "format": "csl_json"},
            headers=hdrs,
        )
        assert r_bad.status_code == 400, f"{bad_item} -> {r_bad.status_code} {r_bad.text}"
        assert r_bad.json()["error"]["code"] == "INVALID_CSL_JSON"
