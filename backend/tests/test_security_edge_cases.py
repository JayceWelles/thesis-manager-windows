"""Additional security & lifecycle regression tests: SQLi/FTS5 injection, Zip Slip, video upload, dedup merge/replace, delete cleanup, change-password."""

from __future__ import annotations

import io
import zipfile

from fastapi.testclient import TestClient

from tests.conftest import STRONG_PASSWORD, make_sample_docx, make_sample_pdf


def test_sqli_and_fts5_injection_resistance(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    r = c.post(
        "/api/v1/literature",
        json={"title": "涉企网络治理安全测试文献", "abstract": "临江区数字治理实证"},
        headers=hdrs,
    )
    assert r.status_code == 201

    sqli_payloads = [
        "' OR 1=1 --",
        '"; DROP TABLE literature; --',
        '临江" OR * NEAR/5 :',
        "1 UNION SELECT password_hash FROM users --",
    ]
    for payload in sqli_payloads:
        res_search = c.get("/api/v1/search", params={"q": payload})
        assert res_search.status_code == 200, f"FTS5 error on payload {payload}: {res_search.text}"
        res_list = c.get("/api/v1/literature", params={"item_type": payload})
        assert res_list.status_code == 200
        assert res_list.json()["total"] == 0

    # Verify literature table is intact
    check = c.get("/api/v1/literature")
    assert check.status_code == 200
    assert check.json()["total"] == 1


def test_zip_slip_docx_rejected_and_video_upload_and_delete_orphan_cleanup(auth_client, test_settings):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. Zip Slip .docx rejected
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<document/>")
        zf.writestr("../../evil_escape.txt", "escaped")
    r_slip = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "slip.docx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=hdrs,
    )
    assert r_slip.status_code == 400
    assert r_slip.json()["error"]["code"] == "ZIP_SLIP_DETECTED"

    # 2. Valid MP4 video magic-bytes upload + Range streaming + delete cleans up blob & FTS
    mp4_bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + (b"\x00" * 1024)
    r_vid = c.post(
        "/api/v1/literature/upload",
        files={"file": ("baoan_interview.mp4", mp4_bytes, "video/mp4")},
        data={"title": "临江企业访谈录像", "item_type": "interview"},
        headers=hdrs,
    )
    assert r_vid.status_code == 201, r_vid.text
    vid = r_vid.json()
    assert vid["files"][0]["detected_kind"] == "video"
    file_id = vid["files"][0]["id"]

    r_part = c.get(f"/api/v1/literature/{vid['id']}/files/{file_id}", headers={"Range": "bytes=4-11"})
    assert r_part.status_code == 206
    assert r_part.content == b"ftypmp42"

    # Delete removes DB row, FTS entry, and orphaned physical blob
    blobs_before = [p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]
    assert len(blobs_before) == 1

    r_del = c.delete(f"/api/v1/literature/{vid['id']}", headers={**hdrs, "If-Match": '"v1"'})
    assert r_del.status_code == 200
    blobs_after = [p for p in (test_settings.resolved_data_dir / "blobs").rglob("*") if p.is_file()]
    assert len(blobs_after) == 0
    assert c.get("/api/v1/search", params={"q": "访谈录像"}).json()["total"] == 0


def test_duplicate_merge_and_replace_and_change_password_revokes_other_sessions(app_instance):
    with TestClient(app_instance) as c1:
        setup = c1.post(
            "/api/v1/auth/setup",
            json={"username": "admin", "display_name": "Admin", "password": STRONG_PASSWORD},
        )
        assert setup.status_code == 201
        hdrs1 = {"X-CSRF-Token": setup.json()["csrf_token"], "Origin": "http://127.0.0.1:8765"}

        # Create minimal record, then upload DOCX with on_duplicate=merge and on_duplicate=replace
        r_base = c1.post(
            "/api/v1/literature",
            json={"title": "临江市临江区涉企网络生态敏捷治理调研报告"},
            headers=hdrs1,
        )
        assert r_base.status_code == 201
        lit_id = r_base.json()["id"]

        r_merge = c1.post(
            "/api/v1/literature/upload",
            files={
                "file": (
                    "report.docx",
                    make_sample_docx(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={
                "on_duplicate": "merge",
                "target_literature_id": lit_id,
                "target_version": "1",
            },
            headers=hdrs1,
        )
        assert r_merge.status_code == 201, r_merge.text
        assert r_merge.json()["version"] == 2
        assert "李明华" in r_merge.json()["authors"]

        # Replace primary file with PDF using version=2
        r_replace = c1.post(
            "/api/v1/literature/upload",
            files={"file": ("report.pdf", make_sample_pdf(), "application/pdf")},
            data={
                "on_duplicate": "replace",
                "target_literature_id": lit_id,
                "target_version": "2",
            },
            headers=hdrs1,
        )
        assert r_replace.status_code == 201
        assert r_replace.json()["version"] == 3

        # Open second session, then change password on c1 -> c2 must be revoked
        with TestClient(app_instance) as c2:
            assert (
                c2.post(
                    "/api/v1/auth/login",
                    json={"username": "admin", "password": STRONG_PASSWORD},
                ).status_code
                == 200
            )
            new_pw = "NewBaoan#MPA2026!Strong$88"
            r_cp = c1.post(
                "/api/v1/auth/change-password",
                json={"current_password": STRONG_PASSWORD, "new_password": new_pw},
                headers=hdrs1,
            )
            assert r_cp.status_code == 200
            # c1 still valid, c2 revoked
            assert c1.get("/api/v1/auth/me").status_code == 200
            assert c2.get("/api/v1/auth/me").status_code == 401
