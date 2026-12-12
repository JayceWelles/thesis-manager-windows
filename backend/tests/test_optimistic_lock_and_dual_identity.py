"""Tests for optimistic locking (409 Conflict) and dual-identity (admin + agent Scoped API Token)."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_optimistic_locking_409_conflict_across_resources(auth_client, app_instance):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # Create a literature item (version=1)
    r_create = c.post(
        "/api/v1/literature",
        json={"title": "涉企网络治理并发测试文献", "year": 2025},
        headers=hdrs,
    )
    assert r_create.status_code == 201
    assert r_create.headers["etag"] == '"v1"'
    lit = r_create.json()
    assert lit["version"] == 1

    # Missing version / If-Match rejected with 428 Precondition Required
    r_no_ver = c.patch(
        f"/api/v1/literature/{lit['id']}",
        json={"reading_status": "skimming"},
        headers=hdrs,
    )
    assert r_no_ver.status_code == 428

    # Create a agent Scoped API Token (read + write)
    r_tok = c.post(
        "/api/v1/auth/tokens",
        json={"name": "muse-sync", "actor_label": "agent", "scopes": ["read", "write"]},
        headers=hdrs,
    )
    assert r_tok.status_code == 201
    muse_token = r_tok.json()["raw_token"]
    token_id = r_tok.json()["id"]

    # 构建工具 updates literature using If-Match: "v1" -> bumps to v2
    with TestClient(app_instance) as muse_client:
        muse_hdrs = {"Authorization": f"Bearer {muse_token}"}
        me = muse_client.get("/api/v1/auth/me", headers=muse_hdrs)
        assert me.status_code == 200
        assert me.json()["actor"] == "agent:muse-sync"
        assert me.json()["actor_type"] == "service"

        r_muse_upd = muse_client.patch(
            f"/api/v1/literature/{lit['id']}",
            json={"reading_status": "deep_read"},
            headers={**muse_hdrs, "If-Match": '"v1"'},
        )
        assert r_muse_upd.status_code == 200
        assert r_muse_upd.json()["version"] == 2
        assert r_muse_upd.json()["updated_by"] == "agent:muse-sync"
        assert r_muse_upd.headers["etag"] == '"v2"'

    # Admin still holds stale version=1 and tries to write -> MUST return 409 Conflict!
    r_conflict = c.patch(
        f"/api/v1/literature/{lit['id']}",
        json={"version": 1, "reading_status": "cited"},
        headers=hdrs,
    )
    assert r_conflict.status_code == 409
    err = r_conflict.json()["error"]
    assert err["code"] == "VERSION_CONFLICT"
    assert err["details"]["current_version"] == 2
    assert err["details"]["current_state"]["updated_by"] == "agent:muse-sync"

    # Also test optimistic lock on notes & PDF annotations
    r_note = c.post(
        f"/api/v1/literature/{lit['id']}/notes",
        json={"title": "批注", "content": "初版笔记"},
        headers=hdrs,
    )
    note = r_note.json()
    assert c.patch(
        f"/api/v1/notes/{note['id']}",
        json={"version": 1, "content": "第二版笔记"},
        headers=hdrs,
    ).status_code == 200
    assert c.patch(
        f"/api/v1/notes/{note['id']}",
        json={"version": 1, "content": "过期覆盖"},
        headers=hdrs,
    ).status_code == 409

    r_ann = c.post(
        f"/api/v1/literature/{lit['id']}/annotations",
        json={
            "page_number": 3,
            "rects": [{"x": 0.1, "y": 0.2, "width": 0.5, "height": 0.04}],
            "quoted_text": "敏捷治理核心要点",
            "comment": "可引用至第2章",
            "color": "yellow",
        },
        headers=hdrs,
    )
    assert r_ann.status_code == 201
    ann = r_ann.json()
    assert c.patch(
        f"/api/v1/annotations/{ann['id']}",
        json={"version": 99, "color": "green"},
        headers=hdrs,
    ).status_code == 409

    # Read-only API token must be blocked on write endpoints (403)
    r_ro = c.post(
        "/api/v1/auth/tokens",
        json={"name": "muse-reader", "actor_label": "agent", "scopes": ["read"]},
        headers=hdrs,
    )
    ro_token = r_ro.json()["raw_token"]
    with TestClient(app_instance) as ro_client:
        r_denied = ro_client.post(
            "/api/v1/tags",
            json={"name": "forbidden-write"},
            headers={"Authorization": f"Bearer {ro_token}"},
        )
        assert r_denied.status_code == 403
        assert r_denied.json()["error"]["code"] == "INSUFFICIENT_SCOPE"

    # Revoke muse-sync token -> immediate 401
    assert c.delete(f"/api/v1/auth/tokens/{token_id}", headers=hdrs).status_code == 200
    with TestClient(app_instance) as revoked_client:
        assert (
            revoked_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {muse_token}"}).status_code
            == 401
        )

    # Audit log distinguishes admin vs agent and NEVER leaks tokens or passwords
    r_audit = c.get("/api/v1/audit-logs", params={"limit": 100})
    assert r_audit.status_code == 200
    logs = r_audit.json()["items"]
    actors = {entry["actor"] for entry in logs}
    assert "admin" in actors
    assert "agent:muse-sync" in actors
    raw_audit_dump = r_audit.text
    assert muse_token not in raw_audit_dump
    assert "Baoan@MPA2026" not in raw_audit_dump
