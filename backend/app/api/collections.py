"""Collections (folders/projects) CRUD with optimistic locking."""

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
from app.core.exceptions import AppError, NotFoundError
from app.models.entities import Collection
from app.schemas.literature import CollectionCreate, CollectionResponse, CollectionUpdate

router = APIRouter(prefix="/collections", tags=["collections"])


def _to_resp(c: Collection) -> CollectionResponse:
    return CollectionResponse(
        id=c.id,
        name=c.name,
        parent_id=c.parent_id,
        description=c.description,
        sort_order=c.sort_order,
        version=c.version,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


@router.get("", response_model=list[CollectionResponse])
def list_collections(
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> list[CollectionResponse]:
    with dbm.read_session() as db:
        rows = db.execute(
            select(Collection).order_by(Collection.sort_order.asc(), Collection.name.asc())
        ).scalars().all()
    return [_to_resp(r) for r in rows]


@router.post("", response_model=CollectionResponse, status_code=201)
def create_collection(
    payload: CollectionCreate,
    response: Response,
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> CollectionResponse:
    with dbm.write_session() as db:
        if payload.parent_id and db.get(Collection, payload.parent_id) is None:
            raise NotFoundError("父级分类", payload.parent_id)
        col = Collection(
            name=payload.name.strip(),
            parent_id=payload.parent_id,
            description=payload.description,
            sort_order=payload.sort_order,
        )
        db.add(col)
        db.flush()
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="collection.create",
            resource_type="collection",
            resource_id=col.id,
            detail={"name": col.name},
        )
    response.headers["ETag"] = format_etag(col.version)
    return _to_resp(col)


@router.patch("/{collection_id}", response_model=CollectionResponse)
def update_collection(
    collection_id: str,
    payload: CollectionUpdate,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> CollectionResponse:
    with dbm.write_session() as db:
        col = db.get(Collection, collection_id)
        if col is None:
            raise NotFoundError("分类文件夹", collection_id)
        verify_optimistic_lock(
            body_version=payload.version,
            if_match=if_match,
            current_version=col.version,
            resource_type="collection",
            resource_id=col.id,
            current_state={"name": col.name, "description": col.description, "version": col.version},
        )
        if payload.name is not None:
            col.name = payload.name.strip()
        if "parent_id" in payload.model_fields_set:
            if payload.parent_id == col.id:
                raise AppError(400, "INVALID_PARENT", "分类不能将自身设为父级")
            if payload.parent_id is not None:
                parent = db.get(Collection, payload.parent_id)
                if parent is None:
                    raise NotFoundError("父级分类", payload.parent_id)
                # Traverse ancestor chain to prevent multi-node parent cycles (e.g. A <-> B -> A)
                visited: set[str] = {col.id}
                cur: Collection | None = parent
                depth = 0
                max_depth = 100
                while cur is not None:
                    if cur.id in visited:
                        raise AppError(
                            400,
                            "INVALID_PARENT",
                            "检测到分类循环父子引用，禁止将当前分类或其子孙节点设为父级",
                        )
                    visited.add(cur.id)
                    depth += 1
                    if depth > max_depth:
                        raise AppError(400, "INVALID_PARENT", "分类层级深度超过安全上限")
                    cur = db.get(Collection, cur.parent_id) if cur.parent_id else None
            col.parent_id = payload.parent_id
        if payload.description is not None:
            col.description = payload.description
        if payload.sort_order is not None:
            col.sort_order = payload.sort_order
        col.version += 1
        db.flush()
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="collection.update",
            resource_type="collection",
            resource_id=col.id,
            detail={"version": col.version},
        )
    response.headers["ETag"] = format_etag(col.version)
    return _to_resp(col)


@router.delete("/{collection_id}")
def delete_collection(
    collection_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, str]:
    with dbm.write_session() as db:
        col = db.get(Collection, collection_id)
        if col is None:
            raise NotFoundError("分类文件夹", collection_id)
        if if_match is not None:
            verify_optimistic_lock(
                body_version=None,
                if_match=if_match,
                current_version=col.version,
                resource_type="collection",
                resource_id=col.id,
            )
        db.delete(col)
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="collection.delete",
            resource_type="collection",
            resource_id=collection_id,
        )
    return {"status": "deleted", "id": collection_id}
