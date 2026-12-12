"""Regression tests for the Reaudit4 M-03 residual gap closed in fix5-resume.

pydantic-core rejects lone UTF-16 surrogates only for *constrained* ``str`` fields. Plain ``str``
fields (``full_text``, ``parent_id``, ``file_asset_id``, ``sha256`` ...) and ``list[str]`` items
(``authors`` / ``keywords`` / ``tag_ids`` / ``collection_ids``) passed them through; they reached
SQLite (``first_author_norm`` UPDATE, ``db.get(Tag, "\\udfff")`` ...) and raised
``UnicodeEncodeError`` -> 500. Every request schema now inherits ``SafeRequestModel`` (422), the
derived ``*_norm`` columns scrub surrogates, and a last-resort handler maps any stray
``UnicodeEncodeError`` to a controlled 422.
"""

from __future__ import annotations

import inspect
import json

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from app.api.literature import _refresh_derived_fields
from app.core.input_safety import contains_lone_surrogate
from app.models.entities import Literature
from app.schemas import auth as auth_schemas
from app.schemas import literature as lit_schemas
from app.schemas import system as system_schemas
from app.schemas.base import SafeRequestModel
from app.services.dedup import normalize_author, normalize_title


def _json_headers(auth_client) -> dict[str, str]:
    return {**auth_client["headers"], "Content-Type": "application/json", "Connection": "close"}


def _assert_utf8_json(resp: httpx.Response) -> dict:
    raw = resp.content
    raw.decode("utf-8")  # strict
    return json.loads(raw)


REQUEST_SCHEMA_SUFFIXES = ("Request", "Create", "Update")


def _request_schemas() -> list[type[BaseModel]]:
    found: list[type[BaseModel]] = []
    for module in (auth_schemas, lit_schemas, system_schemas):
        for name, obj in inspect.getmembers(module, inspect.isclass):
            if obj.__module__ != module.__name__ or not issubclass(obj, BaseModel):
                continue
            if name.endswith(REQUEST_SCHEMA_SUFFIXES) or name == "AnnotationRect":
                found.append(obj)
    return found


def test_fix5_resume_every_request_schema_inherits_surrogate_guard():
    schemas = _request_schemas()
    assert len(schemas) >= 19
    missing = [s.__name__ for s in schemas if not issubclass(s, SafeRequestModel)]
    assert not missing, f"request schemas without SafeRequestModel: {missing}"


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "Ok", "authors": ["\udfff"]},
        {"title": "Ok", "authors": ["张三", "Li \ud800 Si"]},
        {"title": "Ok", "keywords": ["城中村", "\udbff"]},
        {"title": "Ok", "full_text": "plain \ud800 text"},
        {"title": "Ok", "tag_ids": ["\udc00"]},
        {"title": "Ok", "collection_ids": ["\ud800"]},
    ],
)
def test_fix5_resume_literature_create_schema_rejects_surrogates(payload):
    with pytest.raises(ValidationError):
        lit_schemas.LiteratureCreate.model_validate(payload)


def test_fix5_resume_valid_unicode_still_accepted_by_schemas():
    m = lit_schemas.LiteratureCreate.model_validate(
        {"title": "临江 😀", "authors": ["张三", "Ünïcødé"], "keywords": ["城中村"], "full_text": "全文 😀"}
    )
    assert m.authors == ["张三", "Ünïcødé"]
    assert lit_schemas.DuplicateCheckRequest.model_validate({"authors": ["😀"]}).authors == ["😀"]


@pytest.mark.parametrize(
    "raw",
    [
        b'{"title": "Ok", "authors": ["\\udfff"]}',
        b'{"title": "Ok", "authors": ["\\u5f20\\u4e09", "\\ud800"]}',
        b'{"title": "Ok", "keywords": ["\\udbff"]}',
        b'{"title": "Ok", "full_text": "x \\ud800 y"}',
        b'{"title": "Ok", "tag_ids": ["\\udc00"]}',
        b'{"title": "Ok", "collection_ids": ["\\ud800"]}',
    ],
)
def test_fix5_resume_create_literature_list_str_surrogates_422_never_500(auth_client, raw: bytes):
    c = auth_client["client"]
    r = c.post("/api/v1/literature", content=raw, headers=_json_headers(auth_client))
    assert r.status_code == 422, f"{raw!r} -> {r.status_code} {r.text}"
    _assert_utf8_json(r)
    r_list = c.get("/api/v1/literature")
    assert r_list.status_code == 200
    assert _assert_utf8_json(r_list)["total"] == 0


def test_fix5_resume_patch_and_other_endpoints_surrogates_422_never_500(auth_client):
    c = auth_client["client"]
    hdrs = _json_headers(auth_client)
    lit = c.post("/api/v1/literature", json={"title": "代理项补丁测试", "authors": ["张三"]}, headers=hdrs).json()

    cases = [
        ("patch", f"/api/v1/literature/{lit['id']}", b'{"version": 1, "authors": ["\\udfff"]}'),
        ("patch", f"/api/v1/literature/{lit['id']}", b'{"version": 1, "keywords": ["\\ud800"]}'),
        ("patch", f"/api/v1/literature/{lit['id']}", b'{"version": 1, "tag_ids": ["\\ud800"]}'),
        ("post", "/api/v1/literature/check-duplicate", b'{"title": "x", "authors": ["\\udfff"]}'),
        ("post", "/api/v1/literature/check-duplicate", b'{"sha256": "\\ud800"}'),
        ("post", "/api/v1/collections", b'{"name": "c", "parent_id": "\\ud800"}'),
        (
            "post",
            f"/api/v1/literature/{lit['id']}/annotations",
            b'{"page_number": 1, "rects": [{"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.1}],'
            b' "file_asset_id": "\\ud800"}',
        ),
    ]
    for method, url, raw in cases:
        r = getattr(c, method)(url, content=raw, headers=hdrs)
        assert r.status_code == 422, f"{method.upper()} {url} {raw!r} -> {r.status_code} {r.text}"
        _assert_utf8_json(r)

    detail = c.get(f"/api/v1/literature/{lit['id']}")
    assert detail.status_code == 200
    body = _assert_utf8_json(detail)
    assert body["authors"] == ["张三"] and body["version"] == 1
    r_list = c.get("/api/v1/literature")
    assert r_list.status_code == 200 and _assert_utf8_json(r_list)["total"] == 1


def test_fix5_resume_normalizers_never_emit_surrogates():
    for raw in ("\udfff", "Li \ud800 Si", "x\udbff\udc00y", ""):
        for fn in (normalize_title, normalize_author):
            out = fn(raw)
            assert not contains_lone_surrogate(out)
            out.encode("utf-8")
    assert normalize_author(" Zhang-San ") == "zhangsan"
    assert normalize_title("临江：城中村 治理") == "临江城中村治理"


def test_fix5_resume_refresh_derived_fields_scrubs_dirty_values():
    lit = Literature(
        id="x",
        item_type="journal_article",
        title="Bad \ud800 Title",
        authors=["\udfff"],
        keywords=[],
        custom_metadata={},
    )
    _refresh_derived_fields(lit)
    assert not contains_lone_surrogate(lit.title_norm)
    assert not contains_lone_surrogate(lit.first_author_norm)
    assert lit.first_author_norm == "\ufffd"


def test_fix5_resume_stray_unicode_encode_error_maps_to_422(app_instance):
    from fastapi.testclient import TestClient

    def _boom() -> dict:
        "\ud800".encode("utf-8")
        return {}

    app_instance.add_api_route("/__test__/unicode-boom", _boom, methods=["GET"])
    # Move ahead of the SPA catch-all route so the probe endpoint is actually reached.
    app_instance.router.routes.insert(0, app_instance.router.routes.pop())
    with TestClient(app_instance, raise_server_exceptions=False) as tc:
        r = tc.get("/__test__/unicode-boom")
    assert r.status_code == 422, r.text
    body = _assert_utf8_json(r)
    assert body["error"]["code"] == "INVALID_UNICODE"
