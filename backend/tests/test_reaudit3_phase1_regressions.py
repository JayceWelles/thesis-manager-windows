"""Regression tests covering all Phase 1 third-reaudit findings (Reaudit3-Medium-01, Reaudit3-Low-01)."""

from __future__ import annotations

import io
import json
import math
from pathlib import Path

from PIL import Image, TiffImagePlugin
from PIL.TiffImagePlugin import IFDRational

from app.core.config import Settings
from app.core.deps import parse_etag_version
from app.core.exceptions import AppError
from app.services.storage import _extract_safe_dpi
from tests.conftest import make_sample_pdf


def _blob_files(settings: Settings) -> list[Path]:
    blobs_root = settings.resolved_data_dir / "blobs"
    if not blobs_root.exists():
        return []
    return [p for p in blobs_root.rglob("*") if p.is_file()]


def _make_tiff_with_rational_dpi(
    x_res: IFDRational,
    y_res: IFDRational,
    color: tuple[int, int, int] = (40, 110, 190),
    size: tuple[int, int] = (32, 32),
) -> bytes:
    """Create a valid RGB TIFF carrying explicit IFDRational XResolution/YResolution tags."""
    im = Image.new("RGB", size, color)
    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    ifd[282] = x_res  # XResolution
    ifd[283] = y_res  # YResolution
    buf = io.BytesIO()
    im.save(buf, format="TIFF", tiffinfo=ifd)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Reaudit3-Medium-01 (1 & 2): CSL-JSON superscript/circled/huge-digit date-parts,
# 5000-digit integer literals, deeply nested JSON, and valid round-trip control
# ---------------------------------------------------------------------------


def test_reaudit3_m01_csl_json_invalid_date_parts_huge_int_and_deep_nesting_return_400(auth_client):
    c = auth_client["client"]
    hdrs = {**auth_client["headers"], "Connection": "close"}

    # Seed one valid literature first to ensure bad imports never corrupt existing data
    r_seed = c.post(
        "/api/v1/literature/import/bibliography",
        json={
            "content": json.dumps(
                {
                    "type": "webpage",
                    "title": "已入库合法基线文献",
                    "author": [{"literal": "李明华"}],
                    "issued": {"literal": "2024"},
                    "accessed": {"date-parts": [[2024, 5, 20]]},
                },
                ensure_ascii=False,
            ),
            "format": "csl_json",
        },
        headers=hdrs,
    )
    assert r_seed.status_code == 200, r_seed.text
    seed_id = r_seed.json()["imported_ids"][0]

    # 1. Superscript / circled / non-ASCII / 5000-digit accessed.date-parts via BOTH text & file endpoints
    bad_date_parts_values = [
        "2024\u00b9",  # 2024¹
        "\u00b2",  # ²
        "\u2464",  # ⑤
        "9" * 5000,  # >4300 digits
        "\u0662\u0660\u0662\u0664",  # Arabic-Indic digits ٢٠٢٤
        "123456789",  # >8 ASCII digits
    ]
    for bad_part in bad_date_parts_values:
        payload_obj = {
            "type": "webpage",
            "title": "含非法角标或超长数字日期的题录",
            "accessed": {"date-parts": [[bad_part, 5, 20]]},
        }
        raw_json = json.dumps(payload_obj, ensure_ascii=False)

        # Text import endpoint
        r_txt = c.post(
            "/api/v1/literature/import/bibliography",
            json={"content": raw_json, "format": "csl_json"},
            headers=hdrs,
        )
        assert r_txt.status_code == 400, f"text import bad_part={bad_part!r} -> {r_txt.status_code} {r_txt.text}"
        assert r_txt.json()["error"]["code"] == "INVALID_CSL_JSON"

        # File import endpoint
        r_file = c.post(
            "/api/v1/literature/import/bibliography/file",
            files={"file": ("bad_dates.json", raw_json.encode("utf-8"), "application/json")},
            data={"format": "csl_json"},
            headers=hdrs,
        )
        assert r_file.status_code == 400, f"file import bad_part={bad_part!r} -> {r_file.status_code} {r_file.text}"
        assert r_file.json()["error"]["code"] == "INVALID_CSL_JSON"

    # Mixed array containing a valid item + a superscript-date item returns 400 cleanly (never 500)
    mixed_raw = json.dumps(
        [
            {"type": "webpage", "title": "混合数组合法条目", "accessed": {"date-parts": [[2024, 5, 20]]}},
            {"type": "webpage", "title": "混合数组角标条目", "accessed": {"date-parts": [["2024\u00b9", 5, 20]]}},
        ],
        ensure_ascii=False,
    )
    r_mixed = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": mixed_raw, "format": "csl_json"},
        headers=hdrs,
    )
    assert r_mixed.status_code == 400, r_mixed.text
    assert r_mixed.json()["error"]["code"] == "INVALID_CSL_JSON"

    # 2. JSON containing a 5000-digit integer literal (triggers json.loads ValueError > 4300 digits)
    huge_int_raw = '{"title": "5000位整数字面量测试", "volume": ' + ("9" * 5000) + "}"
    r_huge_txt = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": huge_int_raw, "format": "csl_json"},
        headers=hdrs,
    )
    assert r_huge_txt.status_code == 400, r_huge_txt.text
    assert r_huge_txt.json()["error"]["code"] == "INVALID_CSL_JSON"

    r_huge_file = c.post(
        "/api/v1/literature/import/bibliography/file",
        files={"file": ("huge_int.json", huge_int_raw.encode("utf-8"), "application/json")},
        data={"format": "csl_json"},
        headers=hdrs,
    )
    assert r_huge_file.status_code == 400, r_huge_file.text
    assert r_huge_file.json()["error"]["code"] == "INVALID_CSL_JSON"

    # 3. Deeply nested JSON (triggers json.loads RecursionError)
    deep_nested_raw = ("[" * 2000) + '{"title": "超深嵌套测试"}' + ("]" * 2000)
    r_deep_txt = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": deep_nested_raw, "format": "csl_json"},
        headers=hdrs,
    )
    assert r_deep_txt.status_code == 400, r_deep_txt.text
    assert r_deep_txt.json()["error"]["code"] == "INVALID_CSL_JSON"

    r_deep_file = c.post(
        "/api/v1/literature/import/bibliography/file",
        files={"file": ("deep.json", deep_nested_raw.encode("utf-8"), "application/json")},
        data={"format": "csl_json"},
        headers=hdrs,
    )
    assert r_deep_file.status_code == 400, r_deep_file.text
    assert r_deep_file.json()["error"]["code"] == "INVALID_CSL_JSON"

    # 4. Non-standard NaN / Infinity inside CSL-JSON text -> 400 INVALID_CSL_JSON
    r_nan_csl = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": '{"title": "NaN CSL", "issued": {"date-parts": [[NaN]]}}', "format": "csl_json"},
        headers=hdrs,
    )
    assert r_nan_csl.status_code == 400, r_nan_csl.text
    assert r_nan_csl.json()["error"]["code"] == "INVALID_CSL_JSON"

    # 5. Valid control: subsequent batch import works cleanly & existing seed record is unaffected
    valid_batch = [
        {
            "type": "webpage",
            "title": "临江区营商环境治理合法对照文献A",
            "author": [{"literal": "临江市临江区数据局"}],
            "issued": {"literal": "2024"},
            "accessed": {"date-parts": [[2024, 5, 20]]},
        },
        {
            "type": "article-journal",
            "title": "ASCII字符串日期对照文献B",
            "author": [{"literal": "李四"}],
            "issued": {"date-parts": [[2025]]},
            "accessed": {"date-parts": [["2024", "5", "20"]]},
        },
    ]
    r_ok = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": json.dumps(valid_batch, ensure_ascii=False), "format": "csl_json"},
        headers=hdrs,
    )
    assert r_ok.status_code == 200, r_ok.text
    imported_ids = r_ok.json()["imported_ids"]
    assert len(imported_ids) == 2

    lit_a = c.get(f"/api/v1/literature/{imported_ids[0]}", headers={"Connection": "close"}).json()
    assert lit_a["year"] == 2024
    assert lit_a["accessed_date"] == "2024-05-20"
    assert lit_a["csl_json"]["accessed"] == {"date-parts": [[2024, 5, 20]]}

    lit_b = c.get(f"/api/v1/literature/{imported_ids[1]}", headers={"Connection": "close"}).json()
    assert lit_b["year"] == 2025
    assert lit_b["accessed_date"] == "2024-05-20"

    # Verify originally seeded literature is intact
    r_seed_get = c.get(f"/api/v1/literature/{seed_id}", headers={"Connection": "close"})
    assert r_seed_get.status_code == 200
    assert r_seed_get.json()["accessed_date"] == "2024-05-20"


# ---------------------------------------------------------------------------
# Reaudit3-Medium-01 (3): Overlong Range header returns 416 (never 500) + RFC 9110 control
# ---------------------------------------------------------------------------


def test_reaudit3_m01_overlong_range_header_returns_416_and_rfc9110_intact(auth_client):
    c = auth_client["client"]
    hdrs = {**auth_client["headers"], "Connection": "close"}

    pdf_bytes = make_sample_pdf(
        title="Range 边界回归测试文档",
        author="李明华",
        body_lines=["Testing overlong HTTP Range headers against 4300-digit int limit."],
    )
    r_up = c.post(
        "/api/v1/literature/upload",
        files={"file": ("range_test.pdf", pdf_bytes, "application/pdf")},
        headers=hdrs,
    )
    assert r_up.status_code == 201, r_up.text
    lit = r_up.json()
    lit_id = lit["id"]
    file_id = lit["primary_file_id"]
    file_size = lit["files"][0]["size_bytes"]
    assert file_size < 65535

    # 1. Overlong (>20 digits, including 4500-digit) Range headers -> 416 with Content-Range: bytes */{file_size}
    huge_num = "9" * 4500
    for bad_range in (
        f"bytes=0-{huge_num}",
        f"bytes={huge_num}-",
        f"bytes=-{huge_num}",
        f"bytes={huge_num}-{huge_num}",
        f"bytes=0-{'9' * 21}",  # 21 digits exceeds 20-digit upper bound
        "bytes=0-abc",
    ):
        r_bad = c.get(
            f"/api/v1/literature/{lit_id}/files/{file_id}",
            headers={"Range": bad_range, "Connection": "close"},
        )
        assert r_bad.status_code == 416, f"Range={bad_range[:30]!r} -> {r_bad.status_code} {r_bad.text}"
        assert r_bad.headers.get("content-range") == f"bytes */{file_size}"

    # 2. Normal RFC 9110 §14.1.2 control: start < file_size <= end clamps to file_size - 1 -> 206
    r_clamp = c.get(
        f"/api/v1/literature/{lit_id}/files/{file_id}",
        headers={"Range": "bytes=0-65535", "Connection": "close"},
    )
    assert r_clamp.status_code == 206, r_clamp.text
    assert r_clamp.headers.get("content-range") == f"bytes 0-{file_size - 1}/{file_size}"
    assert len(r_clamp.content) == file_size

    # 3. Other invalid ranges remain 416
    for invalid_range in (f"bytes={file_size}-{file_size + 10}", "bytes=20-10", "bytes=-0", "bytes=-"):
        r_inv = c.get(
            f"/api/v1/literature/{lit_id}/files/{file_id}",
            headers={"Range": invalid_range, "Connection": "close"},
        )
        assert r_inv.status_code == 416, f"{invalid_range} -> {r_inv.status_code}"
        assert r_inv.headers.get("content-range") == f"bytes */{file_size}"


# ---------------------------------------------------------------------------
# Reaudit3-Medium-01 (4): Overlong If-Match header returns 400 (never 500) + optimistic lock control
# ---------------------------------------------------------------------------


def test_reaudit3_m01_overlong_if_match_header_returns_400_and_optimistic_lock_intact(auth_client):
    c = auth_client["client"]
    hdrs = {**auth_client["headers"], "Connection": "close"}

    r_create = c.post(
        "/api/v1/literature",
        json={"title": "If-Match 超长头回归测试文献", "year": 2025},
        headers=hdrs,
    )
    assert r_create.status_code == 201, r_create.text
    lit_id = r_create.json()["id"]
    assert r_create.json()["version"] == 1

    # 1. Overlong (>18 digits, including 4500-digit) If-Match headers -> 400 INVALID_IF_MATCH (never 500)
    huge_ver = "9" * 4500
    for bad_if_match in (
        f'"v{huge_ver}"',
        f'W/"v{huge_ver}"',
        huge_ver,
        f'"v{"9" * 19}"',  # 19 digits exceeds 18-digit upper bound
        '"vabc"',
    ):
        r_bad = c.patch(
            f"/api/v1/literature/{lit_id}",
            json={"title": "不应更新成功"},
            headers={**hdrs, "If-Match": bad_if_match},
        )
        assert r_bad.status_code == 400, f"If-Match={bad_if_match[:30]!r} -> {r_bad.status_code} {r_bad.text}"
        assert r_bad.json()["error"]["code"] == "INVALID_IF_MATCH"

    # Non-ASCII Unicode digits also rejected by parse_etag_version directly
    try:
        parse_etag_version('"v\u0662"')
        raise AssertionError("Expected AppError for non-ASCII ETag digit")
    except AppError as exc:
        assert exc.status_code == 400 and exc.code == "INVALID_IF_MATCH"

    # 2. Valid strong If-Match: "v1" -> 200 (version becomes 2)
    r_ok1 = c.patch(
        f"/api/v1/literature/{lit_id}",
        json={"title": "乐观锁合法更新 v1->v2"},
        headers={**hdrs, "If-Match": '"v1"'},
    )
    assert r_ok1.status_code == 200, r_ok1.text
    assert r_ok1.json()["version"] == 2

    # 3. Valid weak If-Match: W/"v2" -> 200 (version becomes 3)
    r_ok2 = c.patch(
        f"/api/v1/literature/{lit_id}",
        json={"title": "弱校验乐观锁更新 v2->v3"},
        headers={**hdrs, "If-Match": 'W/"v2"'},
    )
    assert r_ok2.status_code == 200, r_ok2.text
    assert r_ok2.json()["version"] == 3

    # 4. Stale If-Match: "v1" -> 409 VERSION_CONFLICT
    r_stale = c.patch(
        f"/api/v1/literature/{lit_id}",
        json={"title": "过期版本并发冲突"},
        headers={**hdrs, "If-Match": '"v1"'},
    )
    assert r_stale.status_code == 409, r_stale.text
    assert r_stale.json()["error"]["code"] == "VERSION_CONFLICT"


# ---------------------------------------------------------------------------
# Reaudit3-Medium-01 (5): Non-standard NaN / Infinity / -Infinity JSON bodies return 422 (never 500)
# ---------------------------------------------------------------------------


def test_reaudit3_m01_non_finite_json_request_bodies_return_422_never_500(auth_client):
    c = auth_client["client"]
    hdrs = {
        **auth_client["headers"],
        "Content-Type": "application/json",
        "Connection": "close",
    }

    # 1. Raw JSON payloads with NaN / Infinity / -Infinity on typed int field (year) -> 422
    for raw_body in (
        b'{"title": "Test", "year": NaN}',
        b'{"title": "Test", "year": Infinity}',
        b'{"title": "Test", "year": -Infinity}',
    ):
        r = c.post("/api/v1/literature", content=raw_body, headers=hdrs)
        assert r.status_code == 422, f"body={raw_body!r} -> {r.status_code} {r.text}"
        body_json = r.json()
        assert isinstance(body_json.get("detail"), list) and len(body_json["detail"]) >= 1

    # 2. Raw JSON payloads with nested NaN / Infinity inside free-form custom_metadata -> 422 (no DB pollution)
    for raw_meta_body in (
        b'{"title": "MetaNaN", "custom_metadata": {"score": NaN}}',
        b'{"title": "MetaInf", "custom_metadata": {"nested": [1, {"x": Infinity}, -Infinity]}}',
    ):
        r_meta = c.post("/api/v1/literature", content=raw_meta_body, headers=hdrs)
        assert r_meta.status_code == 422, f"meta={raw_meta_body!r} -> {r_meta.status_code} {r_meta.text}"
        assert isinstance(r_meta.json().get("detail"), list)

    # 3. Valid JSON request still returns 201
    r_ok = c.post(
        "/api/v1/literature",
        content=json.dumps(
            {"title": "合法JSON对照文献", "year": 2025, "custom_metadata": {"score": 0.95}},
            ensure_ascii=False,
        ).encode("utf-8"),
        headers=hdrs,
    )
    assert r_ok.status_code == 201, r_ok.text
    lit = r_ok.json()
    lit_id = lit["id"]

    # 4. PATCH with custom_metadata NaN -> 422 (never 500)
    r_patch_nan = c.patch(
        f"/api/v1/literature/{lit_id}",
        content=b'{"version": 1, "custom_metadata": {"bad": NaN}}',
        headers=hdrs,
    )
    assert r_patch_nan.status_code == 422, r_patch_nan.text
    assert isinstance(r_patch_nan.json().get("detail"), list)

    # 5. Nested NaN / Infinity inside AnnotationCreate.rects -> 422 (never 500)
    for ann_body in (
        b'{"page_number": 1, "rects": [{"x": NaN, "y": 0.1, "width": 0.2, "height": 0.1}]}',
        b'{"page_number": 1, "rects": [{"x": 0.1, "y": Infinity, "width": 0.2, "height": 0.1}]}',
    ):
        r_ann = c.post(
            f"/api/v1/literature/{lit_id}/annotations",
            content=ann_body,
            headers=hdrs,
        )
        assert r_ann.status_code == 422, f"ann={ann_body!r} -> {r_ann.status_code} {r_ann.text}"
        assert isinstance(r_ann.json().get("detail"), list)

    # 6. Non-UTF-8 raw bytes body sent with non-JSON Content-Type -> 422 (no UnicodeDecodeError 500)
    r_bin = c.post(
        "/api/v1/literature",
        content=b"\xff\xfe\xfd",
        headers={**auth_client["headers"], "Content-Type": "text/plain", "Connection": "close"},
    )
    assert r_bin.status_code == 422, f"raw bytes -> {r_bin.status_code} {r_bin.text}"
    assert isinstance(r_bin.json().get("detail"), list)

    # 7. Verify listing literature returns 200 cleanly (zero NaN leaked into SQLite)
    r_list = c.get("/api/v1/literature", headers={"Connection": "close"})
    assert r_list.status_code == 200
    assert r_list.json()["total"] == 1


# ---------------------------------------------------------------------------
# Reaudit3-Low-01: Scanned TIFF with 0/0 and 300/0 XResolution/YResolution accepted with dpi=None
# ---------------------------------------------------------------------------


def test_reaudit3_l01_tiff_zero_denominator_dpi_accepted_and_valid_dpi_preserved(
    auth_client, test_settings
):
    c = auth_client["client"]
    hdrs = {**auth_client["headers"], "Connection": "close"}

    # 1. TIFF with XResolution=YResolution=0/0 -> 201 and dpi=None
    tiff_0_0 = _make_tiff_with_rational_dpi(IFDRational(0, 0), IFDRational(0, 0), color=(20, 80, 160))
    r_0_0 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("scan_0_0_dpi.tiff", tiff_0_0, "image/tiff")},
        data={"title": "零分母0比0扫描TIFF测试", "on_duplicate": "keep_both"},
        headers=hdrs,
    )
    assert r_0_0.status_code == 201, r_0_0.text
    lit_0_0 = r_0_0.json()
    asset_0_0 = lit_0_0["files"][0]
    assert asset_0_0["dpi"] is None
    assert asset_0_0["mime_type"] == "image/tiff"
    assert asset_0_0["width"] == 32 and asset_0_0["height"] == 32

    # Download and verify clean valid TIFF
    dl_0_0 = c.get(
        f"/api/v1/literature/{lit_0_0['id']}/files/{asset_0_0['id']}",
        headers={"Connection": "close"},
    )
    assert dl_0_0.status_code == 200
    assert dl_0_0.content[:4] in (b"II*\x00", b"MM\x00*")

    # 2. TIFF with XResolution=YResolution=300/0 -> 201 and dpi=None
    tiff_300_0 = _make_tiff_with_rational_dpi(IFDRational(300, 0), IFDRational(300, 0), color=(160, 80, 20))
    r_300_0 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("scan_300_0_dpi.tiff", tiff_300_0, "image/tiff")},
        data={"title": "零分母300比0扫描TIFF测试", "on_duplicate": "keep_both"},
        headers=hdrs,
    )
    assert r_300_0.status_code == 201, r_300_0.text
    assert r_300_0.json()["files"][0]["dpi"] is None

    # 3. Control: TIFF with dpi=(300, 300) -> 201 and dpi=300
    tiff_300 = _make_tiff_with_rational_dpi(IFDRational(300, 1), IFDRational(300, 1), color=(60, 180, 90))
    r_300 = c.post(
        "/api/v1/literature/upload",
        files={"file": ("scan_300_dpi.tiff", tiff_300, "image/tiff")},
        data={"title": "标准300DPI扫描TIFF对照", "on_duplicate": "keep_both"},
        headers=hdrs,
    )
    assert r_300.status_code == 201, r_300.text
    assert r_300.json()["files"][0]["dpi"] == 300
    assert len(_blob_files(test_settings)) == 3

    # 4. Helper boundary assertions for _extract_safe_dpi
    assert _extract_safe_dpi(None) is None
    assert _extract_safe_dpi(()) is None
    assert _extract_safe_dpi([300, 300]) is None
    assert _extract_safe_dpi((math.nan, math.nan)) is None
    assert _extract_safe_dpi((math.inf, 300.0)) is None
    assert _extract_safe_dpi((-300.0, 300.0)) is None
    assert _extract_safe_dpi((0.0, 0.0)) is None
    assert _extract_safe_dpi((100001.0, 100001.0)) is None
    assert _extract_safe_dpi(("not-a-number",)) is None
    assert _extract_safe_dpi((True, True)) is None
    assert _extract_safe_dpi((300.0, 300.0)) == 300
    assert _extract_safe_dpi((100000.0, 100000.0)) == 100000
