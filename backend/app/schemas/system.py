"""Schemas for system health, settings, audit logs, and async tasks."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.schemas.base import SafeRequestModel


class HealthResponse(BaseModel):
    status: str
    app_name: str
    version: str
    bind_host: str
    bind_port: int
    database: dict[str, Any]
    storage: dict[str, Any]
    strict_offline_mode: bool
    async_tasks_pending: int
    async_tasks_running: int


class SystemSettingsResponse(BaseModel):
    strict_offline_mode: bool
    data_dir: str
    max_document_bytes: int
    max_video_bytes: int


class SystemSettingsUpdate(SafeRequestModel):
    strict_offline_mode: bool | None = None


class AuditLogResponse(BaseModel):
    id: int
    timestamp: datetime
    actor: str
    actor_type: str
    client_ip: str
    action: str
    resource_type: str
    resource_id: str
    status: str
    detail: dict[str, Any]


class AuditLogListResponse(BaseModel):
    total: int
    items: list[AuditLogResponse]


class AsyncTaskResponse(BaseModel):
    id: str
    task_type: str
    status: str
    progress: int
    message: str
    result: dict[str, Any] | None = None
    error_message: str | None = None
    created_by: str
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class AsyncTaskListResponse(BaseModel):
    total: int
    items: list[AsyncTaskResponse]
