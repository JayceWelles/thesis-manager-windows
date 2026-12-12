"""Chinese + English full-text search and FTS5 reindexing endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from app.core.database import DatabaseManager
from app.core.deps import ActorContext, get_db_manager, require_scope
from app.core.input_safety import MAX_PAGINATION_OFFSET, YEAR_FILTER_MAX, YEAR_FILTER_MIN
from app.models.entities import Literature
from app.schemas.search import SearchHitResponse, SearchResponse
from app.schemas.system import AsyncTaskResponse
from app.services.search import search_literature, sync_literature_fts
from app.services.tasks import ProgressCallback, TaskManager

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=SearchResponse)
def search_endpoint(
    q: str = Query(min_length=1, max_length=500, description="检索关键词（支持中英文、二字核心词及子串兜底）"),
    item_type: str | None = Query(default=None),
    collection_id: str | None = Query(default=None),
    tag_id: str | None = Query(default=None),
    reading_status: str | None = Query(default=None),
    year: int | None = Query(default=None, ge=YEAR_FILTER_MIN, le=YEAR_FILTER_MAX),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=MAX_PAGINATION_OFFSET),
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> SearchResponse:
    with dbm.read_session() as db:
        total, hits = search_literature(
            db,
            query=q,
            item_type=item_type,
            collection_id=collection_id,
            tag_id=tag_id,
            reading_status=reading_status,
            year=year,
            limit=limit,
            offset=offset,
        )
    return SearchResponse(
        query=q,
        total=total,
        items=[
            SearchHitResponse(
                literature_id=h.literature.id,
                item_type=h.literature.item_type,
                title=h.literature.title,
                title_highlight=h.title_highlight,
                authors=list(h.literature.authors or []),
                year=h.literature.year,
                journal_or_venue=h.literature.journal_or_venue,
                reading_status=h.literature.reading_status,
                score=h.score,
                matched_by=h.matched_by,
                snippet=h.snippet,
                version=h.literature.version,
            )
            for h in hits
        ],
    )


@router.post("/reindex-all", response_model=AsyncTaskResponse, status_code=202)
def reindex_all_fts(
    request: Request,
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> AsyncTaskResponse:
    tm: TaskManager = request.app.state.task_manager

    def _run(_task_id: str, progress: ProgressCallback) -> dict[str, int]:
        with dbm.read_session() as db:
            ids = list(db.execute(select(Literature.id)).scalars().all())
        total = len(ids)
        if total == 0:
            progress(100, "无文献需要重建索引")
            return {"reindexed": 0}
        for idx, lit_id in enumerate(ids, start=1):
            with dbm.write_session() as db:
                sync_literature_fts(db, lit_id)
            progress(int(idx * 100 / total), f"正在重建全文索引 ({idx}/{total})")
        return {"reindexed": total}

    task = tm.enqueue(
        task_type="fts_reindex_all",
        created_by=actor.actor,
        payload={},
        handler=_run,
        initial_message="已提交全库中文全文索引重建任务",
    )
    return AsyncTaskResponse(
        id=task.id,
        task_type=task.task_type,
        status=task.status,
        progress=task.progress,
        message=task.message,
        result=task.result_json,
        error_message=task.error_message,
        created_by=task.created_by,
        created_at=task.created_at,
        started_at=task.started_at,
        finished_at=task.finished_at,
    )
