"""Security and functional tests for file uploads: magic bytes, traversal, symlinks, ZIP bomb, XXE, .docm, EXIF, dedup, Range."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image

from app.core.exceptions import SecurityError
from app.services.storage import safe_resolve_under
from tests.conftest import (
    make_docx_with_vba_macro,
    make_docx_with_xxe,
    make_docx_zip_bomb,
    make_jpeg_with_exif,
    make_sample_docx,
    make_sample_pdf,
)


def test_upload_normal_pdf_and_uuid_sharded_storage_and_range_download(auth_client, test_settings):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    pdf_bytes = make_sample_pdf()

    resp = c.post(
        "/api/v1/literature/upload",
        files={"file": ("临江市临江区涉企治理研究.pdf", pdf_bytes, "application/pdf")},
        headers=hdrs,
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["primary_file_id"] is not None
    assert len(data["files"]) == 1
    file_meta = data["files"][0]
    assert file_meta["original_filename"] == "临江市临江区涉企治理研究.pdf"
    assert file_meta["detected_kind"] == "pdf"
    assert file_meta["page_count"] == 1

    # Verify disk storage uses UUID sharded path (NEVER original Chinese filename on disk)
    blobs = list((test_settings.resolved_data_dir / "blobs").rglob("*"))
    blob_files = [p for p in blobs if p.is_file()]
    assert len(blob_files) == 1
    assert "临江" not in blob_files[0].name
    assert not blob_files[0].name.endswith(".pdf")

    # Verify HTTP Range 206 Partial Content streaming
    file_url = f"/api/v1/literature/{data['id']}/files/{file_meta['id']}"
    r_range = c.get(file_url, headers={"Range": "bytes=0-15"})
    assert r_range.status_code == 206
    assert r_range.content == pdf_bytes[:16]
    assert r_range.headers["content-range"].startswith("bytes 0-15/")
    assert r_range.headers["x-content-type-options"] == "nosniff"


def test_upload_exact_and_fuzzy_duplicate_detection_and_actions(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]
    pdf_bytes = make_sample_pdf(
        title="Enterprise Digital Governance in Baoan District",
        author="Zhang Yuhang",
    )

    r1 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("paper_v1.pdf", pdf_bytes, "application/pdf")},
        headers=hdrs,
    )
    assert r1.status_code == 201
    lit1 = r1.json()

    # Exact SHA-256 duplicate returns 409 with merge/replace/keep_both options
    r_dup = c.post(
        "/api/v1/literature/upload",
        files={"file": ("paper_copy.pdf", pdf_bytes, "application/pdf")},
        headers=hdrs,
    )
    assert r_dup.status_code == 409
    err = r_dup.json()["error"]
    assert err["code"] == "DUPLICATE_DETECTED"
    assert err["details"]["match_level"] == "exact_sha256"
    assert set(err["details"]["suggested_actions"]) == {"merge", "replace", "keep_both"}

    # Fuzzy duplicate (different binary PDF bytes, same title/author/year)
    pdf_bytes_2 = make_sample_pdf(
        title="Enterprise Digital Governance in Baoan District",
        author="Zhang Yuhang",
        body_lines=["Slightly re-exported copy with same metadata", "DOI: 10.1000/baoan.2025.001"],
    )
    assert pdf_bytes_2 != pdf_bytes
    r_fuzzy = c.post(
        "/api/v1/literature/upload",
        files={"file": ("paper_wanfang.pdf", pdf_bytes_2, "application/pdf")},
        headers=hdrs,
    )
    assert r_fuzzy.status_code == 409
    assert r_fuzzy.json()["error"]["details"]["match_level"] in ("fuzzy_doi", "fuzzy_metadata")

    # Explicit keep_both succeeds
    r_keep = c.post(
        "/api/v1/literature/upload",
        files={"file": ("paper_wanfang.pdf", pdf_bytes_2, "application/pdf")},
        data={"on_duplicate": "keep_both"},
        headers=hdrs,
    )
    assert r_keep.status_code == 201
    assert r_keep.json()["id"] != lit1["id"]


def test_upload_rejects_invalid_magic_bytes_oversize_traversal_zipbomb_xxe_docm_caj(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. Invalid magic bytes (executable/HTML disguised as .pdf)
    r_fake_pdf = c.post(
        "/api/v1/literature/upload",
        files={"file": ("evil.pdf", b"<html><script>alert(1)</script></html>", "application/pdf")},
        headers=hdrs,
    )
    assert r_fake_pdf.status_code == 415
    assert r_fake_pdf.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    r_exe = c.post(
        "/api/v1/literature/upload",
        files={"file": ("malware.exe", b"MZ\x90\x00\x03\x00\x00\x00", "application/octet-stream")},
        headers=hdrs,
    )
    assert r_exe.status_code == 415

    # 2. Oversized file (> 2MB test limit)
    oversized_pdf = b"%PDF-1.7\n" + (b"0" * (2 * 1024 * 1024 + 512))
    r_big = c.post(
        "/api/v1/literature/upload",
        files={"file": ("huge.pdf", oversized_pdf, "application/pdf")},
        headers=hdrs,
    )
    assert r_big.status_code == 413
    assert r_big.json()["error"]["code"] == "FILE_TOO_LARGE"

    # 3. Path traversal filenames
    for bad_name in ("../../etc/passwd.pdf", "..\\..\\windows\\win.ini.pdf", "sub/dir/a.pdf", "bad\x00name.pdf"):
        r_trav = c.post(
            "/api/v1/literature/upload",
            files={"file": (bad_name, make_sample_pdf(), "application/pdf")},
            headers=hdrs,
        )
        assert r_trav.status_code == 400
        assert r_trav.json()["error"]["code"] in ("PATH_TRAVERSAL_BLOCKED", "INVALID_FILENAME")

    # 4. ZIP Bomb .docx
    r_bomb = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "bomb.docx",
                make_docx_zip_bomb(uncompressed_mb=4),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=hdrs,
    )
    assert r_bomb.status_code == 400
    assert r_bomb.json()["error"]["code"] == "ZIP_BOMB_DETECTED"

    # 5. XXE payload inside .docx
    r_xxe = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "xxe.docx",
                make_docx_with_xxe(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=hdrs,
    )
    assert r_xxe.status_code == 400
    assert r_xxe.json()["error"]["code"] == "XXE_FORBIDDEN"

    # 6. .docm macro file (both by extension and disguised as .docx!)
    r_docm = c.post(
        "/api/v1/literature/upload",
        files={"file": ("macro.docm", make_sample_docx(), "application/vnd.ms-word.document.macroEnabled.12")},
        headers=hdrs,
    )
    assert r_docm.status_code == 400
    assert r_docm.json()["error"]["code"] == "MACRO_FILE_FORBIDDEN"

    r_disguised_macro = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "disguised.docx",
                make_docx_with_vba_macro(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=hdrs,
    )
    assert r_disguised_macro.status_code == 400
    assert r_disguised_macro.json()["error"]["code"] == "MACRO_FILE_FORBIDDEN"

    # 7. .caj guidance response
    r_caj = c.post(
        "/api/v1/literature/upload",
        files={"file": ("cnki_paper.caj", b"CAJ\x00dummydata", "application/octet-stream")},
        headers=hdrs,
    )
    assert r_caj.status_code == 422
    assert r_caj.json()["error"]["code"] == "CAJ_FORMAT_UNSUPPORTED"


def test_image_exif_stripped_and_svg_sandboxed_and_symlink_blocked(auth_client, test_settings, tmp_path):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # Image with EXIF GPS/Camera metadata must be stripped on ingest
    jpeg_bytes = make_jpeg_with_exif()
    r_img = c.post(
        "/api/v1/literature/upload",
        files={"file": ("baoan_field_photo.jpg", jpeg_bytes, "image/jpeg")},
        headers=hdrs,
    )
    assert r_img.status_code == 201
    img_data = r_img.json()
    asset = img_data["files"][0]
    assert asset["exif_stripped"] is True
    assert asset["width"] == 64 and asset["height"] == 64

    dl = c.get(f"/api/v1/literature/{img_data['id']}/files/{asset['id']}")
    assert dl.status_code == 200
    import io
    with Image.open(io.BytesIO(dl.content)) as cleaned:
        assert len(cleaned.getexif()) == 0

    # SVG must be downloaded as attachment with strict sandbox CSP (never inline same-origin)
    svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>'
    r_svg = c.post(
        "/api/v1/literature/upload",
        files={"file": ("diagram.svg", svg_bytes, "image/svg+xml")},
        headers=hdrs,
    )
    assert r_svg.status_code == 201
    svg_id = r_svg.json()["id"]
    svg_file_id = r_svg.json()["files"][0]["id"]
    r_svg_dl = c.get(f"/api/v1/literature/{svg_id}/files/{svg_file_id}")
    assert r_svg_dl.status_code == 200
    assert "attachment" in r_svg_dl.headers["content-disposition"].lower()
    assert "sandbox" in r_svg_dl.headers["content-security-policy"].lower()

    # safe_resolve_under rejects symlinks & escaping paths
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("top-secret", encoding="utf-8")
    symlink_path = test_settings.resolved_data_dir / "blobs" / "evil_link"
    os.symlink(outside, symlink_path)
    with pytest.raises(SecurityError) as exc_info:
        safe_resolve_under(test_settings.resolved_data_dir, symlink_path)
    assert exc_info.value.code == "SYMLINK_FORBIDDEN"

    with pytest.raises(SecurityError) as exc_info2:
        safe_resolve_under(test_settings.resolved_data_dir, Path("/etc/passwd"))
    assert exc_info2.value.code == "PATH_TRAVERSAL_BLOCKED"
