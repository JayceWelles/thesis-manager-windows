"""Authenticated system health, runtime settings, and sanitized audit log endpoints."""

from __future__ import annotations

import shutil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.core.audit import AuditService
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.deps import (
    ActorContext,
    get_audit_service,
    get_db_manager,
    get_settings_dep,
    require_owner_session,
    require_scope,
)
from app.core.input_safety import MAX_PAGINATION_OFFSET
from app.models.entities import AsyncTask, AuditLog, SystemSetting
from app.schemas.system import (
    AuditLogListResponse,
    AuditLogResponse,
    HealthResponse,
    SystemSettingsResponse,
    SystemSettingsUpdate,
)

router = APIRouter(tags=["system"])


def get_strict_offline_mode(db, settings: Settings) -> bool:
    row = db.get(SystemSetting, "strict_offline_mode")
    if row is not None and isinstance(row.value_json, bool):
        return row.value_json
    return settings.strict_offline_mode


@router.get("/system/health", response_model=HealthResponse)
def system_health(
    _actor: ActorContext = Depends(require_scope("read")),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> HealthResponse:
    db_info = dbm.check_integrity()
    usage = shutil.disk_usage(settings.resolved_data_dir)
    with dbm.read_session() as db:
        pending = int(
            db.execute(select(func.count(AsyncTask.id)).where(AsyncTask.status == "pending")).scalar()
            or 0
        )
        running = int(
            db.execute(select(func.count(AsyncTask.id)).where(AsyncTask.status == "running")).scalar()
            or 0
        )
        offline = get_strict_offline_mode(db, settings)

    return HealthResponse(
        status="healthy" if db_info["ok"] else "degraded",
        app_name=settings.app_name,
        version=settings.app_version,
        bind_host=settings.host,
        bind_port=settings.port,
        database=db_info,
        storage={
            "data_dir_exists": settings.resolved_data_dir.exists(),
            "disk_free_bytes": usage.free,
            "disk_total_bytes": usage.total,
        },
        strict_offline_mode=offline,
        async_tasks_pending=pending,
        async_tasks_running=running,
    )


@router.get("/system/settings", response_model=SystemSettingsResponse)
def get_system_settings(
    _actor: ActorContext = Depends(require_scope("read")),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> SystemSettingsResponse:
    with dbm.read_session() as db:
        offline = get_strict_offline_mode(db, settings)
    return SystemSettingsResponse(
        strict_offline_mode=offline,
        data_dir=str(settings.resolved_data_dir),
        max_document_bytes=settings.max_document_bytes,
        max_video_bytes=settings.max_video_bytes,
    )


@router.patch("/system/settings", response_model=SystemSettingsResponse)
def update_system_settings(
    payload: SystemSettingsUpdate,
    actor: ActorContext = Depends(require_owner_session),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> SystemSettingsResponse:
    with dbm.write_session() as db:
        if payload.strict_offline_mode is not None:
            row = db.get(SystemSetting, "strict_offline_mode")
            if row is None:
                row = SystemSetting(
                    key="strict_offline_mode",
                    value_json=payload.strict_offline_mode,
                    updated_by=actor.actor,
                )
                db.add(row)
            else:
                row.value_json = payload.strict_offline_mode
                row.updated_by = actor.actor
            audit.log(
                db,
                actor=actor.actor,
                actor_type=actor.actor_type,
                client_ip=actor.client_ip,
                action="system.settings.update",
                resource_type="system_setting",
                resource_id="strict_offline_mode",
                detail={"strict_offline_mode": payload.strict_offline_mode},
            )
        offline = get_strict_offline_mode(db, settings)
    return SystemSettingsResponse(
        strict_offline_mode=offline,
        data_dir=str(settings.resolved_data_dir),
        max_document_bytes=settings.max_document_bytes,
        max_video_bytes=settings.max_video_bytes,
    )


@router.get("/audit-logs", response_model=AuditLogListResponse)
def list_audit_logs(
    actor_filter: str | None = Query(default=None, alias="actor"),
    action: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_PAGINATION_OFFSET),
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> AuditLogListResponse:
    with dbm.read_session() as db:
        stmt = select(AuditLog)
        count_stmt = select(func.count(AuditLog.id))
        if actor_filter:
            stmt = stmt.where(AuditLog.actor == actor_filter)
            count_stmt = count_stmt.where(AuditLog.actor == actor_filter)
        if action:
            stmt = stmt.where(AuditLog.action == action)
            count_stmt = count_stmt.where(AuditLog.action == action)
        if status:
            stmt = stmt.where(AuditLog.status == status)
            count_stmt = count_stmt.where(AuditLog.status == status)
        total = int(db.execute(count_stmt).scalar() or 0)
        rows = (
            db.execute(stmt.order_by(AuditLog.id.desc()).limit(limit).offset(offset))
            .scalars()
            .all()
        )
    return AuditLogListResponse(
        total=total,
        items=[
            AuditLogResponse(
                id=r.id,
                timestamp=r.timestamp,
                actor=r.actor,
                actor_type=r.actor_type,
                client_ip=r.client_ip,
                action=r.action,
                resource_type=r.resource_type,
                resource_id=r.resource_id,
                status=r.status,
                detail=dict(r.detail_json or {}),
            )
            for r in rows
        ],
    )
