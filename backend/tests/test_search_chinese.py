"""Tests for Chinese full-text search: jieba 2-char recall (临江/数字/涉企/营商), BM25, trigram fallback, XSS-safe highlights, notes sync."""

from __future__ import annotations

from tests.conftest import make_sample_docx


def test_chinese_two_char_terms_bm25_trigram_and_xss_safe_snippets(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # Create collection and tag
    col = c.post("/api/v1/collections", json={"name": "临江实证案例"}, headers=hdrs).json()
    tag = c.post("/api/v1/tags", json={"name": "核心文献"}, headers=hdrs).json()

    # Upload DOCX containing 临江, 数字, 涉企, 营商, and policy number 临江区政府办〔2025〕12号
    r_doc = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "baoan_report.docx",
                make_sample_docx(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"collection_ids": col["id"], "tag_ids": tag["id"]},
        headers=hdrs,
    )
    assert r_doc.status_code == 201
    lit_docx = r_doc.json()

    # Add a second item with XSS-like text in abstract + policy metadata
    r_pol = c.post(
        "/api/v1/literature",
        json={
            "item_type": "policy_doc",
            "title": "关于优化涉企网络营商环境的若干措施",
            "authors": ["临江区数据局"],
            "year": 2025,
            "abstract": "包含敏感标记 <script>alert('xss')</script> 与数字协同机制说明。",
            "custom_metadata": {
                "issuing_agency": "临江区数据局",
                "doc_number": "临江数据〔2025〕8号",
                "authority_level": "区级规范性文件",
            },
        },
        headers=hdrs,
    )
    assert r_pol.status_code == 201
    lit_pol = r_pol.json()

    # Two-character core Chinese keywords MUST be retrievable with BM25 scores and <mark> highlights
    for term in ("临江", "数字", "涉企", "营商"):
        res = c.get("/api/v1/search", params={"q": term})
        assert res.status_code == 200
        body = res.json()
        assert body["total"] >= 2, f"Expected >=2 hits for 2-char Chinese term '{term}', got {body}"
        assert all(item["score"] > 0 for item in body["items"])
        assert any("<mark>" in item["snippet"] or "<mark>" in item["title_highlight"] for item in body["items"])

    # Verify XSS escaping in highlighted snippets (<script> must be HTML-escaped, never raw!)
    res_xss = c.get("/api/v1/search", params={"q": "协同机制"})
    assert res_xss.status_code == 200
    pol_hits = [it for it in res_xss.json()["items"] if it["literature_id"] == lit_pol["id"]]
    assert len(pol_hits) == 1
    assert "<script>" not in pol_hits[0]["snippet"]
    assert "&lt;script&gt;" in pol_hits[0]["snippet"]

    # Trigram substring fallback (exact policy code substring inside body)
    res_tri = c.get("/api/v1/search", params={"q": "临江区政府办〔2025〕12号"})
    assert res_tri.status_code == 200
    assert any(it["literature_id"] == lit_docx["id"] for it in res_tri.json()["items"])

    # Filter by collection & tag
    res_filtered = c.get(
        "/api/v1/search",
        params={"q": "临江", "collection_id": col["id"], "tag_id": tag["id"]},
    )
    assert res_filtered.status_code == 200
    assert [it["literature_id"] for it in res_filtered.json()["items"]] == [lit_docx["id"]]

    # Adding a note syncs into FTS5 immediately
    r_note = c.post(
        f"/api/v1/literature/{lit_docx['id']}/notes",
        json={
            "title": "精读摘记",
            "content": "该案例体现了敏捷治理中的政企容错共治闭环。",
            "note_type": "review_matrix",
        },
        headers=hdrs,
    )
    assert r_note.status_code == 201
    res_note_search = c.get("/api/v1/search", params={"q": "容错共治"})
    assert res_note_search.status_code == 200
    assert any(it["literature_id"] == lit_docx["id"] for it in res_note_search.json()["items"])
