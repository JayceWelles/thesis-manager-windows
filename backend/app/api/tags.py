"""Tags CRUD with optimistic locking."""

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
from app.core.exceptions import ConflictError, NotFoundError
from app.models.entities import Tag
from app.schemas.literature import TagCreate, TagResponse, TagUpdate

router = APIRouter(prefix="/tags", tags=["tags"])


def _to_resp(t: Tag) -> TagResponse:
    return TagResponse(
        id=t.id,
        name=t.name,
        color=t.color,
        version=t.version,
        created_at=t.created_at,
        updated_at=t.updated_at,
    )


@router.get("", response_model=list[TagResponse])
def list_tags(
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> list[TagResponse]:
    with dbm.read_session() as db:
        rows = db.execute(select(Tag).order_by(Tag.name.asc())).scalars().all()
    return [_to_resp(r) for r in rows]


@router.post("", response_model=TagResponse, status_code=201)
def create_tag(
    payload: TagCreate,
    response: Response,
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> TagResponse:
    name = payload.name.strip()
    with dbm.write_session() as db:
        dup = db.execute(select(Tag).where(Tag.name == name)).scalar_one_or_none()
        if dup is not None:
            raise ConflictError("TAG_EXISTS", f"标签 '{name}' 已存在", details={"id": dup.id})
        tag = Tag(name=name, color=payload.color.strip())
        db.add(tag)
        db.flush()
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="tag.create",
            resource_type="tag",
            resource_id=tag.id,
            detail={"name": tag.name},
        )
    response.headers["ETag"] = format_etag(tag.version)
    return _to_resp(tag)


@router.patch("/{tag_id}", response_model=TagResponse)
def update_tag(
    tag_id: str,
    payload: TagUpdate,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> TagResponse:
    with dbm.write_session() as db:
        tag = db.get(Tag, tag_id)
        if tag is None:
            raise NotFoundError("标签", tag_id)
        verify_optimistic_lock(
            body_version=payload.version,
            if_match=if_match,
            current_version=tag.version,
            resource_type="tag",
            resource_id=tag.id,
            current_state={"name": tag.name, "color": tag.color, "version": tag.version},
        )
        if payload.name is not None:
            new_name = payload.name.strip()
            existing = db.execute(select(Tag).where(Tag.name == new_name, Tag.id != tag_id)).scalar_one_or_none()
            if existing is not None:
                raise ConflictError("TAG_EXISTS", f"标签 '{new_name}' 已存在")
            tag.name = new_name
        if payload.color is not None:
            tag.color = payload.color.strip()
        tag.version += 1
        db.flush()
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="tag.update",
            resource_type="tag",
            resource_id=tag.id,
            detail={"version": tag.version},
        )
    response.headers["ETag"] = format_etag(tag.version)
    return _to_resp(tag)


@router.delete("/{tag_id}")
def delete_tag(
    tag_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, str]:
    with dbm.write_session() as db:
        tag = db.get(Tag, tag_id)
        if tag is None:
            raise NotFoundError("标签", tag_id)
        if if_match is not None:
            verify_optimistic_lock(
                body_version=None,
                if_match=if_match,
                current_version=tag.version,
                resource_type="tag",
                resource_id=tag.id,
            )
        db.delete(tag)
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="tag.delete",
            resource_type="tag",
            resource_id=tag_id,
        )
    return {"status": "deleted", "id": tag_id}
