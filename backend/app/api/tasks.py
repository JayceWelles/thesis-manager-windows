"""Asynchronous background task polling and management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select

from app.core.database import DatabaseManager
from app.core.deps import ActorContext, get_db_manager, require_scope
from app.core.exceptions import NotFoundError
from app.core.input_safety import MAX_PAGINATION_OFFSET
from app.models.entities import AsyncTask
from app.schemas.system import AsyncTaskListResponse, AsyncTaskResponse
from app.services.tasks import TaskManager

router = APIRouter(prefix="/tasks", tags=["tasks"])


def _to_resp(t: AsyncTask) -> AsyncTaskResponse:
    return AsyncTaskResponse(
        id=t.id,
        task_type=t.task_type,
        status=t.status,
        progress=t.progress,
        message=t.message,
        result=t.result_json,
        error_message=t.error_message,
        created_by=t.created_by,
        created_at=t.created_at,
        started_at=t.started_at,
        finished_at=t.finished_at,
    )


@router.get("", response_model=AsyncTaskListResponse)
def list_tasks(
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=MAX_PAGINATION_OFFSET),
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> AsyncTaskListResponse:
    with dbm.read_session() as db:
        stmt = select(AsyncTask)
        count_stmt = select(func.count(AsyncTask.id))
        if status:
            stmt = stmt.where(AsyncTask.status == status)
            count_stmt = count_stmt.where(AsyncTask.status == status)
        total = int(db.execute(count_stmt).scalar() or 0)
        rows = (
            db.execute(stmt.order_by(AsyncTask.created_at.desc()).limit(limit).offset(offset))
            .scalars()
            .all()
        )
    return AsyncTaskListResponse(total=total, items=[_to_resp(r) for r in rows])


@router.get("/{task_id}", response_model=AsyncTaskResponse)
def get_task(
    task_id: str,
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> AsyncTaskResponse:
    with dbm.read_session() as db:
        row = db.get(AsyncTask, task_id)
        if row is None:
            raise NotFoundError("异步任务", task_id)
    return _to_resp(row)


@router.post("/{task_id}/cancel", response_model=AsyncTaskResponse)
def cancel_task(
    task_id: str,
    request: Request,
    _actor: ActorContext = Depends(require_scope("write")),
) -> AsyncTaskResponse:
    tm: TaskManager = request.app.state.task_manager
    row = tm.cancel(task_id)
    if row is None:
        raise NotFoundError("异步任务", task_id)
    return _to_resp(row)
