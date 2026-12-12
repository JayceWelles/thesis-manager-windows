"""Literature notes CRUD with optimistic locking and FTS5 sync."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy import select

from app.core.audit import AuditService
from app.core.database import DatabaseManager
from app.core.deps import (
    ActorContext,
    format_etag,
    get_audit_service,
    get_db_manager,
    require_scope,
    verify_optimistic_lock,
)
from app.core.exceptions import NotFoundError
from app.models.entities import Literature, LiteratureNote
from app.schemas.literature import NoteCreate, NoteResponse, NoteUpdate
from app.services.search import sync_literature_fts

router = APIRouter(tags=["notes"])


def _to_resp(n: LiteratureNote) -> NoteResponse:
    return NoteResponse(
        id=n.id,
        literature_id=n.literature_id,
        title=n.title,
        content=n.content,
        note_type=n.note_type,
        version=n.version,
        created_by=n.created_by,
        updated_by=n.updated_by,
        created_at=n.created_at,
        updated_at=n.updated_at,
    )


@router.get("/literature/{literature_id}/notes", response_model=list[NoteResponse])
def list_notes(
    literature_id: str,
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> list[NoteResponse]:
    with dbm.read_session() as db:
        if db.get(Literature, literature_id) is None:
            raise NotFoundError("文献", literature_id)
        rows = (
            db.execute(
                select(LiteratureNote)
                .where(LiteratureNote.literature_id == literature_id)
                .order_by(LiteratureNote.updated_at.desc())
            )
            .scalars()
            .all()
        )
    return [_to_resp(r) for r in rows]


@router.post("/literature/{literature_id}/notes", response_model=NoteResponse, status_code=201)
def create_note(
    literature_id: str,
    payload: NoteCreate,
    response: Response,
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> NoteResponse:
    with dbm.write_session() as db:
        if db.get(Literature, literature_id) is None:
            raise NotFoundError("文献", literature_id)
        note = LiteratureNote(
            literature_id=literature_id,
            title=payload.title.strip(),
            content=payload.content,
            note_type=payload.note_type,
            created_by=actor.actor,
            updated_by=actor.actor,
        )
        db.add(note)
        db.flush()
        sync_literature_fts(db, literature_id)
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="note.create",
            resource_type="literature_note",
            resource_id=note.id,
            detail={"literature_id": literature_id, "note_type": note.note_type},
        )
    response.headers["ETag"] = format_etag(note.version)
    return _to_resp(note)


@router.patch("/notes/{note_id}", response_model=NoteResponse)
def update_note(
    note_id: str,
    payload: NoteUpdate,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> NoteResponse:
    with dbm.write_session() as db:
        note = db.get(LiteratureNote, note_id)
        if note is None:
            raise NotFoundError("文献笔记", note_id)
        verify_optimistic_lock(
            body_version=payload.version,
            if_match=if_match,
            current_version=note.version,
            resource_type="literature_note",
            resource_id=note.id,
            current_state={
                "title": note.title,
                "content": note.content,
                "version": note.version,
                "updated_by": note.updated_by,
            },
        )
        if payload.title is not None:
            note.title = payload.title.strip()
        if payload.content is not None:
            note.content = payload.content
        if payload.note_type is not None:
            note.note_type = payload.note_type
        note.version += 1
        note.updated_by = actor.actor
        db.flush()
        sync_literature_fts(db, note.literature_id)
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="note.update",
            resource_type="literature_note",
            resource_id=note.id,
            detail={"version": note.version},
        )
    response.headers["ETag"] = format_etag(note.version)
    return _to_resp(note)


@router.delete("/notes/{note_id}")
def delete_note(
    note_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, str]:
    with dbm.write_session() as db:
        note = db.get(LiteratureNote, note_id)
        if note is None:
            raise NotFoundError("文献笔记", note_id)
        if if_match is not None:
            verify_optimistic_lock(
                body_version=None,
                if_match=if_match,
                current_version=note.version,
                resource_type="literature_note",
                resource_id=note.id,
            )
        lit_id = note.literature_id
        db.delete(note)
        db.flush()
        sync_literature_fts(db, lit_id)
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="note.delete",
            resource_type="literature_note",
            resource_id=note_id,
        )
    return {"status": "deleted", "id": note_id}
