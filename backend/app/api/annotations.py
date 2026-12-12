"""Structured non-destructive PDF annotation endpoints with optimistic locking."""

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
from app.models.entities import FileAsset, Literature, LiteratureFile, PdfAnnotation
from app.schemas.literature import (
    AnnotationCreate,
    AnnotationRect,
    AnnotationResponse,
    AnnotationUpdate,
)

router = APIRouter(tags=["annotations"])


def _to_resp(a: PdfAnnotation) -> AnnotationResponse:
    return AnnotationResponse(
        id=a.id,
        literature_id=a.literature_id,
        file_asset_id=a.file_asset_id,
        page_number=a.page_number,
        rects=[AnnotationRect(**r) for r in (a.rects_json or [])],
        quoted_text=a.quoted_text,
        comment=a.comment,
        color=a.color,
        version=a.version,
        created_by=a.created_by,
        updated_by=a.updated_by,
        created_at=a.created_at,
        updated_at=a.updated_at,
    )


@router.get("/literature/{literature_id}/annotations", response_model=list[AnnotationResponse])
def list_annotations(
    literature_id: str,
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> list[AnnotationResponse]:
    with dbm.read_session() as db:
        if db.get(Literature, literature_id) is None:
            raise NotFoundError("文献", literature_id)
        rows = (
            db.execute(
                select(PdfAnnotation)
                .where(PdfAnnotation.literature_id == literature_id)
                .order_by(PdfAnnotation.page_number.asc(), PdfAnnotation.created_at.asc())
            )
            .scalars()
            .all()
        )
    return [_to_resp(r) for r in rows]


@router.post("/literature/{literature_id}/annotations", response_model=AnnotationResponse, status_code=201)
def create_annotation(
    literature_id: str,
    payload: AnnotationCreate,
    response: Response,
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> AnnotationResponse:
    with dbm.write_session() as db:
        lit = db.get(Literature, literature_id)
        if lit is None:
            raise NotFoundError("文献", literature_id)

        target_file_asset_id: str | None
        if payload.file_asset_id is not None:
            candidate_id = payload.file_asset_id.strip()
            if not candidate_id:
                raise AppError(400, "INVALID_FILE_ASSET", "file_asset_id 不能为空")
            asset = db.get(FileAsset, candidate_id)
            if asset is None:
                raise NotFoundError("文献文件资产", candidate_id)
            attached = db.execute(
                select(LiteratureFile).where(
                    LiteratureFile.literature_id == literature_id,
                    LiteratureFile.file_asset_id == candidate_id,
                )
            ).scalar_one_or_none()
            if attached is None and lit.primary_file_id != candidate_id:
                raise AppError(
                    400,
                    "FILE_ASSET_NOT_ATTACHED",
                    "指定的 file_asset_id 不属于当前文献",
                )
            target_file_asset_id = candidate_id
        else:
            target_file_asset_id = lit.primary_file_id

        ann = PdfAnnotation(
            literature_id=literature_id,
            file_asset_id=target_file_asset_id,
            page_number=payload.page_number,
            rects_json=[r.model_dump() for r in payload.rects],
            quoted_text=payload.quoted_text,
            comment=payload.comment,
            color=payload.color.strip(),
            created_by=actor.actor,
            updated_by=actor.actor,
        )
        db.add(ann)
        db.flush()
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="annotation.create",
            resource_type="pdf_annotation",
            resource_id=ann.id,
            detail={"literature_id": literature_id, "page_number": ann.page_number},
        )
    response.headers["ETag"] = format_etag(ann.version)
    return _to_resp(ann)


@router.patch("/annotations/{annotation_id}", response_model=AnnotationResponse)
def update_annotation(
    annotation_id: str,
    payload: AnnotationUpdate,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> AnnotationResponse:
    with dbm.write_session() as db:
        ann = db.get(PdfAnnotation, annotation_id)
        if ann is None:
            raise NotFoundError("PDF 标注", annotation_id)
        verify_optimistic_lock(
            body_version=payload.version,
            if_match=if_match,
            current_version=ann.version,
            resource_type="pdf_annotation",
            resource_id=ann.id,
            current_state={
                "quoted_text": ann.quoted_text,
                "comment": ann.comment,
                "color": ann.color,
                "version": ann.version,
            },
        )
        if payload.rects is not None:
            ann.rects_json = [r.model_dump() for r in payload.rects]
        if payload.quoted_text is not None:
            ann.quoted_text = payload.quoted_text
        if payload.comment is not None:
            ann.comment = payload.comment
        if payload.color is not None:
            ann.color = payload.color.strip()
        ann.version += 1
        ann.updated_by = actor.actor
        db.flush()
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="annotation.update",
            resource_type="pdf_annotation",
            resource_id=ann.id,
            detail={"version": ann.version},
        )
    response.headers["ETag"] = format_etag(ann.version)
    return _to_resp(ann)


@router.delete("/annotations/{annotation_id}")
def delete_annotation(
    annotation_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, str]:
    with dbm.write_session() as db:
        ann = db.get(PdfAnnotation, annotation_id)
        if ann is None:
            raise NotFoundError("PDF 标注", annotation_id)
        if if_match is not None:
            verify_optimistic_lock(
                body_version=None,
                if_match=if_match,
                current_version=ann.version,
                resource_type="pdf_annotation",
                resource_id=ann.id,
            )
        db.delete(ann)
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="annotation.delete",
            resource_type="pdf_annotation",
            resource_id=annotation_id,
        )
    return {"status": "deleted", "id": annotation_id}
