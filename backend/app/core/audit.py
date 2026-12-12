"""Sanitized audit logging to SQLite and rotating local audit log file."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import AuditLog

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "new_password",
        "current_password",
        "password_hash",
        "token",
        "raw_token",
        "api_token",
        "session_token",
        "secret",
        "secret_key",
        "authorization",
        "cookie",
        "csrf_token",
        "full_text",
        "content",
        "abstract",
        "quoted_text",
        "comment",
        "snapshot_md",
        "snapshot_html",
        "notes",
        "body",
    }
)


def sanitize_detail(detail: dict[str, Any] | None) -> dict[str, Any]:
    """Strip sensitive fields and truncate long values before persisting audit details."""
    if not detail:
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in detail.items():
        lk = str(k).lower()
        if lk in SENSITIVE_KEYS or any(s in lk for s in ("password", "secret", "token", "cookie")):
            cleaned[k] = "[REDACTED]"
            continue
        if isinstance(v, dict):
            cleaned[k] = sanitize_detail(v)
        elif isinstance(v, list):
            cleaned[k] = [
                sanitize_detail(item) if isinstance(item, dict) else str(item)[:200]
                for item in v[:20]
            ]
        elif isinstance(v, str):
            cleaned[k] = v[:300]
        else:
            cleaned[k] = v
    return cleaned


class AuditService:
    """Writes sanitized audit events to both SQLite audit_logs and a rotating JSONL file."""

    def __init__(self, logs_dir: Path) -> None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = logs_dir / "audit.jsonl"
        self._logger = logging.getLogger(f"thesis_manager.audit.{id(self)}")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False
        handler = RotatingFileHandler(
            filename=str(self.log_path),
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger.addHandler(handler)
        self._handler = handler

    def log(
        self,
        db: Session,
        *,
        actor: str,
        actor_type: str,
        client_ip: str,
        action: str,
        resource_type: str = "",
        resource_id: str = "",
        status: str = "success",
        detail: dict[str, Any] | None = None,
    ) -> AuditLog:
        safe_detail = sanitize_detail(detail)
        now = datetime.now(timezone.utc)
        entry = AuditLog(
            timestamp=now,
            actor=(actor or "anonymous")[:128],
            actor_type=(actor_type or "anonymous")[:32],
            client_ip=(client_ip or "unknown")[:64],
            action=(action or "")[:128],
            resource_type=(resource_type or "")[:64],
            resource_id=(resource_id or "")[:128],
            status=(status or "success")[:32],
            detail_json=safe_detail,
        )
        db.add(entry)
        try:
            self._logger.info(
                json.dumps(
                    {
                        "ts": now.isoformat(),
                        "actor": entry.actor,
                        "actor_type": entry.actor_type,
                        "client_ip": entry.client_ip,
                        "action": entry.action,
                        "resource_type": entry.resource_type,
                        "resource_id": entry.resource_id,
                        "status": entry.status,
                        "detail": safe_detail,
                    },
                    ensure_ascii=False,
                )
            )
        except OSError:
            pass
        return entry

    def close(self) -> None:
        self._logger.removeHandler(self._handler)
        self._handler.close()
