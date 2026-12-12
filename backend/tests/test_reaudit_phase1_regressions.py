"""Regression tests covering all Phase 1 reaudit findings (Reaudit-Medium-01~05, Reaudit-Low-01~02)."""

from __future__ import annotations

import io
import json
import os
import random
import socket
import struct
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from bs4 import BeautifulSoup
from PIL import Image, ImageOps

from app.api import literature as lit_api
from app.core.exceptions import SecurityError
from app.services import storage as storage_svc
from app.services import web_snapshot as ws_svc
from app.services.storage import safe_resolve_under
from tests.conftest import make_jpeg_with_exif, make_sample_docx, make_sample_pdf

BACKEND_DIR = Path(__file__).resolve().parents[1]
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _wait_task(client, task_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/api/v1/tasks/{task_id}")
        assert r.status_code == 200
        body = r.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"Task {task_id} did not finish within {timeout}s")


def _blob_files(test_settings) -> list[Path]:
    blobs_root = test_settings.resolved_data_dir / "blobs"
    if not blobs_root.exists():
        return []
    return [p for p in blobs_root.rglob("*") if p.is_file()]


def _make_docx_corrupt_crc() -> bytes:
    """Create a valid DOCX ZIP and corrupt the stored CRC-32 of word/document.xml."""
    raw = bytearray(make_sample_docx())
    # Locate central directory and local header for word/document.xml and flip a CRC byte
    # Easiest deterministic approach: build a clean zip and corrupt CRC in both local & CD headers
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
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Baoan CRC Test</w:t></w:r></w:p></w:body></w:document>",
        )
    data = bytearray(buf.getvalue())
    # Flip CRC-32 inside the central directory entry for word/document.xml
    cd_marker = b"PK\x01\x02"
    pos = 0
    while True:
        idx = data.find(cd_marker, pos)
        if idx == -1:
            break
        name_len = struct.unpack_from("<H", data, idx + 28)[0]
        fname = bytes(data[idx + 46 : idx + 46 + name_len])
        if fname == b"word/document.xml":
            # CRC-32 is at offset 16 in central directory header
            data[idx + 16] ^= 0xFF
            lh_off = struct.unpack_from("<I", data, idx + 42)[0]
            # CRC-32 is at offset 14 in local file header
            data[lh_off + 14] ^= 0xFF
            break
        pos = idx + 4
    _ = raw
    return bytes(data)


def _make_docx_corrupt_deflate_stream() -> bytes:
    """Create a DOCX ZIP whose compressed deflate payload bytes are corrupted (triggers zlib.error)."""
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
            ('<?xml version="1.0" encoding="UTF-8"?><w:document>' + ("A" * 2048) + "</w:document>"),
        )
    data = bytearray(buf.getvalue())
    cd_marker = b"PK\x01\x02"
    pos = 0
    while True:
        idx = data.find(cd_marker, pos)
        if idx == -1:
            break
        name_len = struct.unpack_from("<H", data, idx + 28)[0]
        fname = bytes(data[idx + 46 : idx + 46 + name_len])
        if fname == b"word/document.xml":
            lh_off = struct.unpack_from("<I", data, idx + 42)[0]
            lh_name_len, lh_extra_len = struct.unpack_from("<HH", data, lh_off + 26)
            comp_size = struct.unpack_from("<I", data, idx + 20)[0]
            payload_start = lh_off + 30 + lh_name_len + lh_extra_len
            # Overwrite compressed deflate stream bytes with invalid deflate tokens
            for i in range(min(comp_size, 16)):
                data[payload_start + i] = 0xFF
            break
        pos = idx + 4
    return bytes(data)


def _make_docx_with_header_mutation(*, set_encrypted_bit: bool = False, compress_method: int | None = None) -> bytes:
    """Create a DOCX ZIP and mutate local + central directory flags/compression method."""
    raw = bytearray(make_sample_docx())
    cd_marker = b"PK\x01\x02"
    pos = 0
    while True:
        idx = raw.find(cd_marker, pos)
        if idx == -1:
            break
        name_len = struct.unpack_from("<H", raw, idx + 28)[0]
        fname = bytes(raw[idx + 46 : idx + 46 + name_len])
        if fname == b"word/document.xml":
            lh_off = struct.unpack_from("<I", raw, idx + 42)[0]
            if set_encrypted_bit:
                cd_flags = struct.unpack_from("<H", raw, idx + 8)[0] | 0x0001
                struct.pack_into("<H", raw, idx + 8, cd_flags)
                lh_flags = struct.unpack_from("<H", raw, lh_off + 6)[0] | 0x0001
                struct.pack_into("<H", raw, lh_off + 6, lh_flags)
            if compress_method is not None:
                struct.pack_into("<H", raw, idx + 10, compress_method)
                struct.pack_into("<H", raw, lh_off + 8, compress_method)
            break
        pos = idx + 4
    return bytes(raw)


def _make_textured_rgb_image(size: tuple[int, int] = (256, 256)) -> Image.Image:
    """Create deterministic photo-like textured RGB image (much smaller in JPEG than PNG)."""
    rng = random.Random(42)  # noqa: S311  # deterministic test image pixels only
    w, h = size
    buf = bytearray(w * h * 3)
    idx = 0
    for y in range(h):
        for x in range(w):
            buf[idx] = (x + rng.randint(0, 40)) % 256
            buf[idx + 1] = (y + rng.randint(0, 40)) % 256
            buf[idx + 2] = ((x ^ y) + rng.randint(0, 60)) % 256
            idx += 3
    return Image.frombytes("RGB", size, bytes(buf))


def _make_mpo_like_jpeg_with_exif() -> bytes:
    """Create a real Pillow-detected MPO image (dual-frame JPEG with MPF APP2 marker) plus EXIF."""
    img1 = _make_textured_rgb_image((64, 64))
    exif = img1.getexif()
    exif[0x010F] = "PhoneCameraMake"
    exif[0x0110] = "DualLens-MPO"
    buf1 = io.BytesIO()
    img1.save(buf1, format="JPEG", quality=85, exif=exif.tobytes())
    jpeg1 = buf1.getvalue()

    img2 = Image.new("RGB", (32, 32), (200, 50, 50))
    buf2 = io.BytesIO()
    img2.save(buf2, format="JPEG", quality=80)
    jpeg2 = buf2.getvalue()

    # Construct minimal valid APP2 MPF header (big-endian 'MM\x00*') pointing to 2 images
    # MPF payload starts with b"MPF\x00" + TIFF header + IFD with Version(0xB000), NumberOfImages(0xB001)=2, MPEntry(0xB002)
    mp_entry_offset = 8 + 2 + (3 * 12) + 4  # TIFF header (8) + count (2) + 3 entries (36) + next_ifd (4) = 50
    mp_ifd = bytearray()
    mp_ifd += b"MM\x00*" + struct.pack(">I", 8)
    mp_ifd += struct.pack(">H", 3)
    # Tag 0xB000 MPFVersion (UNDEFINED, 4, "0100")
    mp_ifd += struct.pack(">HHI4s", 0xB000, 7, 4, b"0100")
    # Tag 0xB001 NumberOfImages (LONG, 1, 2)
    mp_ifd += struct.pack(">HHII", 0xB001, 4, 1, 2)
    # Tag 0xB002 MPEntry (UNDEFINED, 32, offset=mp_entry_offset)
    mp_ifd += struct.pack(">HHII", 0xB002, 7, 32, mp_entry_offset)
    mp_ifd += struct.pack(">I", 0)  # next IFD
    # 2 MP entries (16 bytes each); compute offset of jpeg2 after inserting APP2 segment
    app2_payload_len = 4 + len(mp_ifd) + 32
    app2_segment_len = 2 + 2 + app2_payload_len
    first_img_size = len(jpeg1) + app2_segment_len
    # Offset in MPF is relative to start of MPF TIFF header (after SOI(2) + APP2(2) + len(2) + 'MPF\0'(4) = 10)
    second_img_offset = first_img_size - 10
    mp_ifd += struct.pack(">IIHH", 0x030000, first_img_size, 0, 0) + struct.pack(">I", 0)[:0]
    # Rebuild exact 16-byte MP entries: attr(4), size(4), offset(4), dep1(2), dep2(2)
    mp_ifd = mp_ifd[:-12]
    mp_ifd += struct.pack(">IIIHH", 0x00030000, first_img_size, 0, 0, 0)
    mp_ifd += struct.pack(">IIIHH", 0x00000000, len(jpeg2), second_img_offset, 0, 0)

    mpf_payload = b"MPF\x00" + bytes(mp_ifd)
    app2 = b"\xff\xe2" + struct.pack(">H", len(mpf_payload) + 2) + mpf_payload
    mpo_bytes = jpeg1[:2] + app2 + jpeg1[2:] + jpeg2
    return mpo_bytes


# ---------------------------------------------------------------------------
# Reaudit-Medium-01: DOCX ZIP stream decompression exceptions & batch staging isolation
# ---------------------------------------------------------------------------


def test_reaudit_m01_corrupt_crc_deflate_encrypted_and_unsupported_docx_return_400(
    auth_client, test_settings
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. Corrupt CRC-32 .docx -> 400 INVALID_DOCX (NEVER 500)
    r_crc = c.post(
        "/api/v1/literature/upload",
        files={"file": ("corrupt_crc.docx", _make_docx_corrupt_crc(), DOCX_MIME)},
        headers=hdrs,
    )
    assert r_crc.status_code == 400, f"Expected 400, got {r_crc.status_code}: {r_crc.text}"
    assert r_crc.json()["error"]["code"] == "INVALID_DOCX"

    # 2. Corrupt deflate stream .docx (zlib.error) -> 400 INVALID_DOCX
    r_deflate = c.post(
        "/api/v1/literature/upload",
        files={"file": ("corrupt_deflate.docx", _make_docx_corrupt_deflate_stream(), DOCX_MIME)},
        headers=hdrs,
    )
    assert r_deflate.status_code == 400, f"Expected 400, got {r_deflate.status_code}: {r_deflate.text}"
    assert r_deflate.json()["error"]["code"] == "INVALID_DOCX"

    # 3. Encrypted .docx -> 400 ENCRYPTED_DOCX_UNSUPPORTED with clear Chinese message
    r_enc = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "encrypted.docx",
                _make_docx_with_header_mutation(set_encrypted_bit=True),
                DOCX_MIME,
            )
        },
        headers=hdrs,
    )
    assert r_enc.status_code == 400, f"Expected 400, got {r_enc.status_code}: {r_enc.text}"
    assert r_enc.json()["error"]["code"] == "ENCRYPTED_DOCX_UNSUPPORTED"
    assert "加密" in r_enc.json()["error"]["message"]

    # 4. Unsupported ZIP compression algorithm (Deflate64 = 9) -> 400 UNSUPPORTED_DOCX_COMPRESSION
    r_algo = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "deflate64.docx",
                _make_docx_with_header_mutation(compress_method=9),
                DOCX_MIME,
            )
        },
        headers=hdrs,
    )
    assert r_algo.status_code == 400, f"Expected 400, got {r_algo.status_code}: {r_algo.text}"
    assert r_algo.json()["error"]["code"] == "UNSUPPORTED_DOCX_COMPRESSION"

    # Zero orphaned blobs on disk
    assert len(_blob_files(test_settings)) == 0


def test_reaudit_m01_batch_upload_isolates_encrypted_docx_and_staging_crash_zero_orphans(
    auth_client, test_settings, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    pdf_a = make_sample_pdf(
        title="Baoan Enterprise Ecosystem Study Alpha",
        author="Author A",
        body_lines=["Valid PDF A content", "DOI: 10.1000/reaudit.m01.a"],
    )
    pdf_b = make_sample_pdf(
        title="Shenzhen Agile Governance Report Beta",
        author="Author B",
        body_lines=["Valid PDF B content", "DOI: 10.1000/reaudit.m01.b"],
    )

    # Batch [validA.pdf, encrypted.docx, validB.pdf] MUST complete with 2 imported, 1 rejected, 0 orphans
    r_batch = c.post(
        "/api/v1/literature/upload/batch",
        files=[
            ("files", ("validA.pdf", pdf_a, "application/pdf")),
            (
                "files",
                (
                    "encrypted.docx",
                    _make_docx_with_header_mutation(set_encrypted_bit=True),
                    DOCX_MIME,
                ),
            ),
            ("files", ("validB.pdf", pdf_b, "application/pdf")),
        ],
        headers=hdrs,
    )
    assert r_batch.status_code == 202, r_batch.text
    task = _wait_task(c, r_batch.json()["id"])
    assert task["status"] == "completed", task
    assert len(task["result"]["imported_ids"]) == 2
    assert len(task["result"]["rejected_files"]) == 1
    assert task["result"]["rejected_files"][0]["error"] == "ENCRYPTED_DOCX_UNSUPPORTED"
    assert len(_blob_files(test_settings)) == 2

    # Unexpected non-AppError exception during synchronous staging must NOT crash whole batch
    real_save = lit_api.save_uploaded_file

    def flaky_save(upload, settings):
        if upload.filename == "boom.pdf":
            raise RuntimeError("simulated unexpected staging error")
        return real_save(upload, settings)

    monkeypatch.setattr(lit_api, "save_uploaded_file", flaky_save)

    pdf_c = make_sample_pdf(
        title="Digital Regulation Policy Gamma",
        author="Author C",
        body_lines=["Valid PDF C content", "DOI: 10.1000/reaudit.m01.c"],
    )
    pdf_d = make_sample_pdf(
        title="Business Environment Reform Delta",
        author="Author D",
        body_lines=["Valid PDF D content", "DOI: 10.1000/reaudit.m01.d"],
    )
    r_batch2 = c.post(
        "/api/v1/literature/upload/batch",
        files=[
            ("files", ("validC.pdf", pdf_c, "application/pdf")),
            ("files", ("boom.pdf", pdf_c, "application/pdf")),
            ("files", ("validD.pdf", pdf_d, "application/pdf")),
        ],
        headers=hdrs,
    )
    assert r_batch2.status_code == 202, r_batch2.text
    task2 = _wait_task(c, r_batch2.json()["id"])
    assert task2["status"] == "completed", task2
    assert len(task2["result"]["imported_ids"]) == 2
    assert len(task2["result"]["rejected_files"]) == 1
    assert task2["result"]["rejected_files"][0]["error"] == "UPLOAD_FAILED"
    assert len(_blob_files(test_settings)) == 4


def test_reaudit_m01_strip_exif_unexpected_pillow_exception_returns_400(
    auth_client, test_settings, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    def broken_transpose(_img):
        raise ValueError("unexpected Pillow internal error")

    monkeypatch.setattr(ImageOps, "exif_transpose", broken_transpose)
    r = c.post(
        "/api/v1/literature/upload",
        files={"file": ("weird.jpg", make_jpeg_with_exif(), "image/jpeg")},
        headers=hdrs,
    )
    assert r.status_code == 400, f"Expected 400 (not 500), got {r.status_code}: {r.text}"
    assert r.json()["error"]["code"] == "INVALID_IMAGE"
    assert len(_blob_files(test_settings)) == 0


# ---------------------------------------------------------------------------
# Reaudit-Medium-02: Web snapshot fetch outside DB write lock, bad subimage degrade, zero orphans
# ---------------------------------------------------------------------------


def test_reaudit_m02_slow_web_snapshot_does_not_block_task_polling(
    auth_client, app_instance, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    def fake_public_dns(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public_dns)

    fetch_started = threading.Event()
    release_fetch = threading.Event()

    def slow_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/slow-article":
            fetch_started.set()
            # Simulate 1.5s slow remote network I/O
            release_fetch.wait(timeout=1.5)
            return httpx.Response(
                200,
                text="<html><head><title>慢速抓取非阻塞测试</title></head><body><article><p>正文内容</p></article></body></html>",
                headers={"Content-Type": "text/html; charset=utf-8"},
            )
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(slow_handler)
    try:
        r = c.post(
            "/api/v1/literature/web-snapshot",
            json={
                "url": "https://slow-gov.example.org/slow-article",
                "localize_images": False,
                "async_mode": True,
            },
            headers=hdrs,
        )
        assert r.status_code == 202, r.text
        task_id = r.json()["id"]

        # Wait until background thread is actively blocked inside the 1.5s HTTP fetch
        assert fetch_started.wait(timeout=3.0), "Background web snapshot fetch did not start"

        # Poll task status & literature list while remote fetch is still sleeping!
        # Must NOT block behind dbm.write_lock.
        t0 = time.monotonic()
        r_poll = c.get(f"/api/v1/tasks/{task_id}")
        r_list = c.get("/api/v1/literature")
        elapsed = time.monotonic() - t0

        assert r_poll.status_code == 200
        assert r_list.status_code == 200
        assert elapsed < 0.5, f"Task polling was blocked by web snapshot fetch for {elapsed:.3f}s!"

        release_fetch.set()
        done = _wait_task(c, task_id)
        assert done["status"] == "completed", done
        assert done["result"]["title"] == "慢速抓取非阻塞测试"
    finally:
        release_fetch.set()
        app_instance.state.web_snapshot_transport = None


def test_reaudit_m02_bad_subimage_degrades_and_invalid_collection_rollback_zero_orphans(
    auth_client, app_instance, test_settings, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    def fake_public_dns(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public_dns)

    ok_jpg = make_jpeg_with_exif()
    # Valid PNG magic bytes header, but truncated/corrupt body so Pillow fails decoding
    corrupt_png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDRcorrupt_garbage_stream"

    html_mixed = """<!doctype html>
<html>
<head><title>混合子图降级测试</title></head>
<body>
  <article>
    <h1>临江政务调研页面</h1>
    <p>包含一张正常图片与一张损坏图片：</p>
    <img id="good" src="/img/ok.jpg" alt="正常图" />
    <img id="bad" src="/img/corrupt.png" alt="损坏图" />
  </article>
</body>
</html>"""

    # 1. Snapshot with [ok.jpg, corrupt.png] -> 201 Created, bad image degraded, 0 orphan blobs
    def mixed_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/mixed":
            return httpx.Response(200, text=html_mixed, headers={"Content-Type": "text/html; charset=utf-8"})
        if request.url.path == "/img/ok.jpg":
            return httpx.Response(200, content=ok_jpg, headers={"Content-Type": "image/jpeg"})
        if request.url.path == "/img/corrupt.png":
            return httpx.Response(200, content=corrupt_png, headers={"Content-Type": "image/png"})
        return httpx.Response(404)

    app_instance.state.web_snapshot_transport = httpx.MockTransport(mixed_handler)
    try:
        r_ok = c.post(
            "/api/v1/literature/web-snapshot",
            json={"url": "https://case.example.org/mixed", "localize_images": True},
            headers=hdrs,
        )
        assert r_ok.status_code == 201, r_ok.text
        lit = r_ok.json()
        roles = [f["role"] for f in lit["files"]]
        assert roles.count("snapshot_image") == 1
        assert roles.count("snapshot_html") == 1
        # Exact 2 blobs on disk (ok.jpg + snapshot.html), ZERO orphans
        assert len(_blob_files(test_settings)) == 2

        r_html = c.get(f"/api/v1/literature/{lit['id']}/snapshot", params={"format": "html"})
        assert r_html.status_code == 200
        assert "local-snapshot.invalid" not in r_html.text
        soup = BeautifulSoup(r_html.text, "html.parser")
        imgs = soup.find_all("img")
        srcs = [img.get("src") for img in imgs if img.get("src")]
        assert len(srcs) == 1
        assert str(srcs[0]).startswith(f"/api/v1/literature/{lit['id']}/files/")

        # 2. Invalid collection_id -> 404 NOT_FOUND and ZERO new orphan blobs
        before_blobs = len(_blob_files(test_settings))
        r_bad_col = c.post(
            "/api/v1/literature/web-snapshot",
            json={
                "url": "https://case.example.org/mixed",
                "localize_images": True,
                "collection_ids": ["non-existent-collection-id"],
            },
            headers=hdrs,
        )
        assert r_bad_col.status_code == 404, r_bad_col.text
        assert len(_blob_files(test_settings)) == before_blobs

        # 3. Mid-flight deletion of collection AFTER pre-check (forces DB rollback AFTER blobs staged) -> 0 orphans
        r_col = c.post("/api/v1/collections", json={"name": "临时分类"}, headers=hdrs)
        assert r_col.status_code == 201
        temp_col_id = r_col.json()["id"]

        def delete_col_mid_fetch(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/mid-rollback":
                # Delete the collection while fetch is in flight, before DB persist
                c.delete(f"/api/v1/collections/{temp_col_id}", headers=hdrs)
                return httpx.Response(200, text=html_mixed, headers={"Content-Type": "text/html; charset=utf-8"})
            if request.url.path == "/img/ok.jpg":
                return httpx.Response(200, content=ok_jpg, headers={"Content-Type": "image/jpeg"})
            return httpx.Response(404)

        app_instance.state.web_snapshot_transport = httpx.MockTransport(delete_col_mid_fetch)
        r_rb = c.post(
            "/api/v1/literature/web-snapshot",
            json={
                "url": "https://case.example.org/mid-rollback",
                "localize_images": True,
                "collection_ids": [temp_col_id],
            },
            headers=hdrs,
        )
        assert r_rb.status_code == 404, r_rb.text
        assert len(_blob_files(test_settings)) == before_blobs
    finally:
        app_instance.state.web_snapshot_transport = None


# ---------------------------------------------------------------------------
# Reaudit-Medium-03: Image EXIF stripping preserves real format, MIME, GIF frames, and JPEG size
# ---------------------------------------------------------------------------


def test_reaudit_m03_image_exif_strip_preserves_jpeg_mpo_webp_tiff_gif_bmp_and_size(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. JPEG with EXIF + textured photo -> remains JPEG (\xff\xd8\xff), empty EXIF, far smaller than PNG
    photo = _make_textured_rgb_image((256, 256))
    exif = photo.getexif()
    exif[0x010F] = "SecretSurveyCamera"
    exif[0x0110] = "SecretSurveyModel"
    exif[0x0131] = "SecretFirmware"
    jpg_buf = io.BytesIO()
    photo.save(jpg_buf, format="JPEG", quality=90, exif=exif.tobytes())
    png_ref_buf = io.BytesIO()
    photo.save(png_ref_buf, format="PNG", optimize=True)
    png_ref_size = len(png_ref_buf.getvalue())

    r_jpg = c.post(
        "/api/v1/literature/upload",
        files={"file": ("survey_photo.jpg", jpg_buf.getvalue(), "image/jpeg")},
        headers=hdrs,
    )
    assert r_jpg.status_code == 201, r_jpg.text
    jpg_lit = r_jpg.json()
    jpg_file = jpg_lit["files"][0]
    assert jpg_file["mime_type"] == "image/jpeg"
    dl_jpg = c.get(f"/api/v1/literature/{jpg_lit['id']}/files/{jpg_file['id']}")
    assert dl_jpg.status_code == 200
    assert dl_jpg.headers["content-type"].startswith("image/jpeg")
    assert dl_jpg.content.startswith(b"\xff\xd8\xff")
    assert len(dl_jpg.content) < png_ref_size * 0.6, (
        f"Cleaned JPEG ({len(dl_jpg.content)}B) unexpectedly bloated compared to PNG ({png_ref_size}B)"
    )
    with Image.open(io.BytesIO(dl_jpg.content)) as im:
        assert im.format == "JPEG"
        assert len(im.getexif()) == 0
    assert b"SecretSurveyCamera" not in dl_jpg.content

    # 2. MPO (dual-frame smartphone JPEG) -> normalized to JPEG (\xff\xd8\xff) & image/jpeg, empty EXIF
    mpo_bytes = _make_mpo_like_jpeg_with_exif()
    with Image.open(io.BytesIO(mpo_bytes)) as check_mpo:
        assert check_mpo.format == "MPO"
    r_mpo = c.post(
        "/api/v1/literature/upload",
        files={"file": ("phone_dual.jpg", mpo_bytes, "image/jpeg")},
        headers=hdrs,
    )
    assert r_mpo.status_code == 201, r_mpo.text
    mpo_lit = r_mpo.json()
    mpo_file = mpo_lit["files"][0]
    assert mpo_file["mime_type"] == "image/jpeg"
    dl_mpo = c.get(f"/api/v1/literature/{mpo_lit['id']}/files/{mpo_file['id']}")
    assert dl_mpo.status_code == 200
    assert dl_mpo.headers["content-type"].startswith("image/jpeg")
    assert dl_mpo.content.startswith(b"\xff\xd8\xff")
    with Image.open(io.BytesIO(dl_mpo.content)) as im:
        assert im.format == "JPEG"
        assert len(im.getexif()) == 0
    assert b"PhoneCameraMake" not in dl_mpo.content

    # 3. WebP with EXIF -> remains RIFF...WEBP & image/webp, empty EXIF
    webp_buf = io.BytesIO()
    photo.resize((64, 64)).save(webp_buf, format="WEBP", exif=exif.tobytes())
    r_webp = c.post(
        "/api/v1/literature/upload",
        files={"file": ("chart.webp", webp_buf.getvalue(), "image/webp")},
        headers=hdrs,
    )
    assert r_webp.status_code == 201, r_webp.text
    webp_lit = r_webp.json()
    webp_file = webp_lit["files"][0]
    assert webp_file["mime_type"] == "image/webp"
    dl_webp = c.get(f"/api/v1/literature/{webp_lit['id']}/files/{webp_file['id']}")
    assert dl_webp.status_code == 200
    assert dl_webp.headers["content-type"].startswith("image/webp")
    assert dl_webp.content[:4] == b"RIFF" and dl_webp.content[8:12] == b"WEBP"
    with Image.open(io.BytesIO(dl_webp.content)) as im:
        assert im.format == "WEBP"
        assert len(im.getexif()) == 0

    # 4. TIFF with EXIF/tag_v2 -> remains II*\0 or MM\0* & image/tiff, sensitive EXIF tags stripped
    tiff_buf = io.BytesIO()
    Image.new("RGB", (48, 48), (30, 60, 90)).save(tiff_buf, format="TIFF", exif=exif.tobytes())
    r_tiff = c.post(
        "/api/v1/literature/upload",
        files={"file": ("scan.tiff", tiff_buf.getvalue(), "image/tiff")},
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
    assert b"SecretSurveyCamera" not in dl_tiff.content
    assert b"SecretFirmware" not in dl_tiff.content
    with Image.open(io.BytesIO(dl_tiff.content)) as im:
        assert im.format == "TIFF"
        sensitive_tags = {271, 272, 305, 306, 315, 34665, 34853}
        assert sensitive_tags.isdisjoint(set(im.tag_v2.keys()))
        assert sensitive_tags.isdisjoint(set(im.getexif().keys()))

    # 5. Animated GIF (3 frames + secret comment) -> remains GIF89a, 3 frames preserved, comment stripped
    gif_buf = io.BytesIO()
    gf1 = Image.new("RGBA", (32, 32), (255, 0, 0, 255))
    gf2 = Image.new("RGBA", (32, 32), (0, 255, 0, 255))
    gf3 = Image.new("RGBA", (32, 32), (0, 0, 255, 255))
    gf1.save(
        gif_buf,
        format="GIF",
        save_all=True,
        append_images=[gf2, gf3],
        duration=[80, 120, 160],
        loop=0,
        comment=b"SecretLocationComment",
    )
    r_gif = c.post(
        "/api/v1/literature/upload",
        files={"file": ("flow.gif", gif_buf.getvalue(), "image/gif")},
        headers=hdrs,
    )
    assert r_gif.status_code == 201, r_gif.text
    gif_lit = r_gif.json()
    gif_file = gif_lit["files"][0]
    assert gif_file["mime_type"] == "image/gif"
    dl_gif = c.get(f"/api/v1/literature/{gif_lit['id']}/files/{gif_file['id']}")
    assert dl_gif.status_code == 200
    assert dl_gif.headers["content-type"].startswith("image/gif")
    assert dl_gif.content.startswith((b"GIF89a", b"GIF87a"))
    assert b"SecretLocationComment" not in dl_gif.content
    with Image.open(io.BytesIO(dl_gif.content)) as im:
        assert im.format == "GIF"
        assert getattr(im, "n_frames", 1) == 3

    # 6. BMP -> remains BM & image/bmp
    bmp_buf = io.BytesIO()
    Image.new("RGB", (32, 32), (10, 200, 100)).save(bmp_buf, format="BMP")
    r_bmp = c.post(
        "/api/v1/literature/upload",
        files={"file": ("bitmap.bmp", bmp_buf.getvalue(), "image/bmp")},
        headers=hdrs,
    )
    assert r_bmp.status_code == 201, r_bmp.text
    bmp_lit = r_bmp.json()
    bmp_file = bmp_lit["files"][0]
    dl_bmp = c.get(f"/api/v1/literature/{bmp_lit['id']}/files/{bmp_file['id']}")
    assert dl_bmp.status_code == 200
    assert dl_bmp.headers["content-type"].startswith("image/bmp")
    assert dl_bmp.content.startswith(b"BM")


# ---------------------------------------------------------------------------
# Reaudit-Medium-04: parse_csl_json strict author & structured field type validation
# ---------------------------------------------------------------------------


def test_reaudit_m04_csl_json_author_and_field_validation(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. author: 123 -> 400 INVALID_CSL_JSON (NEVER 500)
    r_int = c.post(
        "/api/v1/literature/import/bibliography",
        json={
            "content": json.dumps({"title": "Bad CSL Int Author", "type": "book", "author": 123}),
            "format": "csl_json",
        },
        headers=hdrs,
    )
    assert r_int.status_code == 400, f"Expected 400, got {r_int.status_code}: {r_int.text}"
    assert r_int.json()["error"]["code"] == "INVALID_CSL_JSON"

    # 2. author: true / false / [123] -> 400 INVALID_CSL_JSON
    for bad_payload in (
        {"title": "Bad Bool Author", "type": "book", "author": True},
        {"title": "Bad False Author", "type": "book", "author": False},
        {"title": "Bad List Element", "type": "book", "author": [123]},
        {"title": "Bad Keywords", "type": "book", "keywords": 999},
        {"title": "Bad Issued", "type": "book", "issued": True},
    ):
        r_bad = c.post(
            "/api/v1/literature/import/bibliography",
            json={"content": json.dumps(bad_payload), "format": "csl_json"},
            headers=hdrs,
        )
        assert r_bad.status_code == 400, f"{bad_payload} -> {r_bad.status_code} {r_bad.text}"
        assert r_bad.json()["error"]["code"] == "INVALID_CSL_JSON"

    # 3. Single dict author: {"literal": "临江市数据局"} -> normalized to ["临江市数据局"]
    r_dict = c.post(
        "/api/v1/literature/import/bibliography",
        json={
            "content": json.dumps(
                {
                    "title": "单对象作者规范化测试报告",
                    "type": "report",
                    "author": {"literal": "临江市数据局"},
                },
                ensure_ascii=False,
            ),
            "format": "csl_json",
        },
        headers=hdrs,
    )
    assert r_dict.status_code == 200, r_dict.text
    lit_id_1 = r_dict.json()["imported_ids"][0]
    lit1 = c.get(f"/api/v1/literature/{lit_id_1}").json()
    assert lit1["authors"] == ["临江市数据局"]

    # 4. Single string author: "张三" -> normalized to ["张三"] (NOT ["张", "三"])
    r_str = c.post(
        "/api/v1/literature/import/bibliography",
        json={
            "content": json.dumps(
                {
                    "title": "单字符串作者规范化测试论文",
                    "type": "article-journal",
                    "author": "张三",
                },
                ensure_ascii=False,
            ),
            "format": "csl_json",
        },
        headers=hdrs,
    )
    assert r_str.status_code == 200, r_str.text
    lit_id_2 = r_str.json()["imported_ids"][0]
    lit2 = c.get(f"/api/v1/literature/{lit_id_2}").json()
    assert lit2["authors"] == ["张三"]


# ---------------------------------------------------------------------------
# Reaudit-Medium-05: HTTP Range clamping per RFC 9110 §14.1.2
# ---------------------------------------------------------------------------


def test_reaudit_m05_http_range_clamps_end_and_rejects_unsatisfiable(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # Pad PDF with trailing PDF comment to exact 1641 bytes to mirror exact reaudit PoC
    base_pdf = make_sample_pdf(title="RFC 9110 Range Clamping Test")
    if len(base_pdf) < 1641:
        pad_len = 1641 - len(base_pdf)
        pdf_bytes = base_pdf + (b"%" + b"x" * (pad_len - 2) + b"\n" if pad_len >= 2 else b"\n" * pad_len)
    else:
        pdf_bytes = base_pdf
    file_size = len(pdf_bytes)

    r_up = c.post(
        "/api/v1/literature/upload",
        files={"file": ("range_test.pdf", pdf_bytes, "application/pdf")},
        headers=hdrs,
    )
    assert r_up.status_code == 201, r_up.text
    lit = r_up.json()
    file_url = f"/api/v1/literature/{lit['id']}/files/{lit['files'][0]['id']}"

    # 1. Range: bytes=0-65535 on small PDF -> 206 with clamped Content-Range: bytes 0-(size-1)/size
    r1 = c.get(file_url, headers={"Range": "bytes=0-65535"})
    assert r1.status_code == 206, r1.text
    assert r1.headers["content-range"] == f"bytes 0-{file_size - 1}/{file_size}"
    assert int(r1.headers["content-length"]) == file_size
    assert r1.content == pdf_bytes

    # 2. Tail chunk Range: bytes=1000-65535 -> 206 clamped to file_size - 1
    r2 = c.get(file_url, headers={"Range": "bytes=1000-65535"})
    assert r2.status_code == 206
    assert r2.headers["content-range"] == f"bytes 1000-{file_size - 1}/{file_size}"
    assert r2.content == pdf_bytes[1000:]

    # 3. Valid suffix range bytes=-64 -> 206
    r3 = c.get(file_url, headers={"Range": "bytes=-64"})
    assert r3.status_code == 206
    assert r3.headers["content-range"] == f"bytes {file_size - 64}-{file_size - 1}/{file_size}"
    assert r3.content == pdf_bytes[-64:]

    # 4. Unsatisfiable ranges MUST still return 416 with Content-Range: bytes */size
    for bad_range in (
        f"bytes={file_size}-{file_size + 100}",
        "bytes=500-100",
        "bytes=-0",
        "bytes=-",
    ):
        r_bad = c.get(file_url, headers={"Range": bad_range})
        assert r_bad.status_code == 416, f"{bad_range} expected 416, got {r_bad.status_code}"
        assert r_bad.headers.get("content-range") == f"bytes */{file_size}"


# ---------------------------------------------------------------------------
# Reaudit-Low-01: Alembic include_object ignores FTS5 tables & Windows is_junction defense
# ---------------------------------------------------------------------------


def test_reaudit_l01_alembic_check_ignores_fts5_and_junction_blocked(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "alembic_check_data"
    alembic_exe = Path(sys.executable).parent / "alembic"
    env = os.environ.copy()
    env["THESIS_DATA_DIR"] = str(data_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    up = subprocess.run(
        [str(alembic_exe), "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert up.returncode == 0, up.stderr

    chk = subprocess.run(
        [str(alembic_exe), "check"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk.returncode == 0, f"alembic check failed (likely FTS5 tables not ignored):\n{chk.stdout}\n{chk.stderr}"

    # Verify safe_resolve_under rejects Windows NTFS junctions via Path.is_junction()
    base = tmp_path / "data_root"
    junction_dir = base / "blobs" / "junction_dir"
    junction_dir.mkdir(parents=True, exist_ok=True)
    target = junction_dir / "file.bin"

    real_is_junction = getattr(Path, "is_junction", None)

    def fake_is_junction(self: Path) -> bool:
        if self == junction_dir:
            return True
        return bool(real_is_junction(self)) if callable(real_is_junction) else False

    monkeypatch.setattr(Path, "is_junction", fake_is_junction, raising=False)
    with pytest.raises(SecurityError) as exc_info:
        safe_resolve_under(base, target)
    assert exc_info.value.code == "SYMLINK_FORBIDDEN"


# ---------------------------------------------------------------------------
# Reaudit-Low-02: Whitespace-only title/name rejected (422) & httpx.Client(trust_env=False)
# ---------------------------------------------------------------------------


def test_reaudit_l02_whitespace_only_strings_rejected_and_httpx_trust_env_false(
    auth_client, test_settings, monkeypatch
):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. Pure whitespace required fields rejected with 422 on create & update
    assert c.post("/api/v1/collections", json={"name": "   \t  "}, headers=hdrs).status_code == 422
    assert c.post("/api/v1/tags", json={"name": "   "}, headers=hdrs).status_code == 422
    assert c.post("/api/v1/literature", json={"title": "   \n "}, headers=hdrs).status_code == 422

    # Valid with surrounding whitespace gets stripped cleanly
    r_col = c.post("/api/v1/collections", json={"name": "  临江区政策  "}, headers=hdrs)
    assert r_col.status_code == 201
    assert r_col.json()["name"] == "临江区政策"
    assert (
        c.patch(
            f"/api/v1/collections/{r_col.json()['id']}",
            json={"version": 1, "name": "   "},
            headers=hdrs,
        ).status_code
        == 422
    )

    r_tag = c.post("/api/v1/tags", json={"name": "  数字治理  "}, headers=hdrs)
    assert r_tag.status_code == 201
    assert r_tag.json()["name"] == "数字治理"
    assert (
        c.patch(
            f"/api/v1/tags/{r_tag.json()['id']}",
            json={"version": 1, "name": "   "},
            headers=hdrs,
        ).status_code
        == 422
    )

    r_lit = c.post("/api/v1/literature", json={"title": "  涉企网络生态研究  "}, headers=hdrs)
    assert r_lit.status_code == 201
    assert r_lit.json()["title"] == "涉企网络生态研究"
    assert (
        c.patch(
            f"/api/v1/literature/{r_lit.json()['id']}",
            json={"version": 1, "title": "   "},
            headers=hdrs,
        ).status_code
        == 422
    )

    # 2. Verify web_snapshot._ssrf_safe_get initializes httpx.Client with trust_env=False
    captured_kwargs: list[dict] = []
    real_client = httpx.Client

    def spy_client(*args, **kwargs):
        captured_kwargs.append(dict(kwargs))
        return real_client(*args, **kwargs)

    def fake_public_dns(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public_dns)
    monkeypatch.setattr(ws_svc.httpx, "Client", spy_client)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")

    transport = httpx.MockTransport(
        lambda _req: httpx.Response(200, text="<html><body>ok</body></html>", headers={"Content-Type": "text/html"})
    )
    final_url, body, _ct = ws_svc._ssrf_safe_get(
        "https://env-isolation.example.org/test",
        settings=test_settings,
        max_bytes=1024 * 1024,
        transport=transport,
    )
    assert final_url == "https://env-isolation.example.org/test"
    assert b"ok" in body
    assert captured_kwargs and captured_kwargs[0].get("trust_env") is False
    assert storage_svc._is_symlink_or_junction(Path(test_settings.resolved_data_dir)) is False
