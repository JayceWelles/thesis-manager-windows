"""Tests for async task queue, WAL health check, and zero-CDN offline OpenAPI docs."""

from __future__ import annotations

import time

from tests.conftest import make_sample_docx, make_sample_pdf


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


def test_async_tasks_batch_upload_bib_import_and_reindex(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. Async batch upload
    r_batch = c.post(
        "/api/v1/literature/upload/batch",
        files=[
            ("files", ("p1.pdf", make_sample_pdf(title="Batch Paper One"), "application/pdf")),
            (
                "files",
                (
                    "p2.docx",
                    make_sample_docx(title="批量导入中文文档测试"),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
        ],
        headers=hdrs,
    )
    assert r_batch.status_code == 202, r_batch.text
    task1 = _wait_task(c, r_batch.json()["id"])
    assert task1["status"] == "completed"
    assert task1["progress"] == 100
    assert len(task1["result"]["imported_ids"]) == 2

    # 2. Async bibliography import
    ris_data = "TY  - JOUR\nTI  - 异步题录导入测试文献\nAU  - 张三\nPY  - 2025\nER  -\n"
    r_bib = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": ris_data, "format": "ris", "async_mode": True},
        headers=hdrs,
    )
    assert r_bib.status_code == 202
    task2 = _wait_task(c, r_bib.json()["id"])
    assert task2["status"] == "completed"
    assert task2["result"]["imported_count"] == 1

    # 3. Async FTS reindex-all
    r_re = c.post("/api/v1/search/reindex-all", headers=hdrs)
    assert r_re.status_code == 202
    task3 = _wait_task(c, r_re.json()["id"])
    assert task3["status"] == "completed"
    assert task3["result"]["reindexed"] >= 3

    # List tasks
    r_list = c.get("/api/v1/tasks")
    assert r_list.status_code == 200
    assert r_list.json()["total"] >= 3


def test_health_wal_mode_and_offline_openapi_docs(auth_client):
    c = auth_client["client"]

    h = c.get("/api/v1/system/health")
    assert h.status_code == 200
    data = h.json()
    assert data["status"] == "healthy"
    assert data["bind_host"] == "127.0.0.1"
    assert data["database"]["journal_mode"] == "wal"
    assert data["database"]["ok"] is True
    assert data["database"]["foreign_keys"] is True

    # Authenticated OpenAPI 3.1 JSON & zero-CDN HTML docs
    spec = c.get("/api/v1/openapi.json")
    assert spec.status_code == 200
    spec_json = spec.json()
    assert spec_json["openapi"].startswith("3.")
    assert "/api/v1/literature/upload" in spec_json["paths"]

    docs = c.get("/api/v1/docs")
    assert docs.status_code == 200
    assert "cdn.jsdelivr.net" not in docs.text
    assert "http://" not in docs.text and "https://" not in docs.text
