"""Literature CRUD, secure file upload, bibliography import, web snapshot, and streaming file download."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from bs4 import BeautifulSoup
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.system import get_strict_offline_mode
from app.core.audit import AuditService
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.deps import (
    ActorContext,
    format_etag,
    get_audit_service,
    get_db_manager,
    get_settings_dep,
    require_scope,
    verify_optimistic_lock,
)
from app.core.exceptions import AppError, ConflictError, NotFoundError, SecurityError
from app.core.input_safety import (
    MAX_PAGINATION_OFFSET,
    MAX_RESOURCE_VERSION,
    YEAR_FILTER_MAX,
    YEAR_FILTER_MIN,
    safe_urlparse,
)
from app.models.entities import (
    Collection,
    FileAsset,
    Literature,
    LiteratureCollection,
    LiteratureFile,
    LiteratureTag,
    PdfAnnotation,
    Tag,
)
from app.schemas.literature import (
    BibliographyImportRequest,
    BibliographyImportResult,
    DuplicateCheckRequest,
    DuplicateCheckResponse,
    DuplicateItemResponse,
    FileAssetResponse,
    ItemType,
    LiteratureCreate,
    LiteratureListResponse,
    LiteratureResponse,
    LiteratureUpdate,
    WebSnapshotRequest,
)
from app.schemas.system import AsyncTaskResponse
from app.services.bibliography import (
    BibRecord,
    build_csl_json,
    decode_text_bytes,
    parse_bibliography,
)
from app.services.dedup import (
    DuplicateCandidate,
    find_duplicates,
    normalize_author,
    normalize_title,
)
from app.services.parsers import (
    ExtractedDocument,
    extract_docx_metadata_and_text,
    extract_pdf_metadata_and_text,
)
from app.services.search import delete_literature_fts, sync_literature_fts
from app.services.storage import (
    StoredBlobInfo,
    delete_blob_file,
    iter_file_range,
    resolve_blob_path,
    save_bytes_blob,
    save_uploaded_file,
)
from app.services.tasks import ProgressCallback, TaskManager
from app.services.web_snapshot import WebSnapshotResult, fetch_web_snapshot, validate_ssrf_url

router = APIRouter(prefix="/literature", tags=["literature"])

RANGE_RE = re.compile(r"^bytes=([0-9]{0,20})-([0-9]{0,20})$")


def _parse_id_csv(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    # Reaudit4 M-01: legacy/dirty stored URLs (e.g. "http://[2025]/policy") make urlparse raise
    # ValueError; fall back to the stripped raw text so duplicate detection never crashes.
    parsed = safe_urlparse(raw)
    if parsed is None:
        return raw
    if not parsed.scheme or not parsed.netloc:
        return raw.rstrip("/").lower()
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{scheme}://{netloc}{path}{query}"


def _collect_and_delete_unreferenced_assets(db: Session, asset_ids: list[str]) -> list[str]:
    """Delete DB FileAsset records whose references dropped to zero and return disk paths to unlink."""
    orphan_paths: list[str] = []
    for aid in dict.fromkeys(asset_ids):
        if not aid:
            continue
        link_refs = int(
            db.execute(
                select(func.count(LiteratureFile.id)).where(
                    LiteratureFile.file_asset_id == aid
                )
            ).scalar()
            or 0
        )
        lit_refs = int(
            db.execute(
                select(func.count(Literature.id)).where(
                    (Literature.primary_file_id == aid)
                    | (Literature.snapshot_html_file_id == aid)
                )
            ).scalar()
            or 0
        )
        if link_refs == 0 and lit_refs == 0:
            db.execute(
                update(PdfAnnotation)
                .where(PdfAnnotation.file_asset_id == aid)
                .values(file_asset_id=None)
            )
            fa = db.get(FileAsset, aid)
            if fa is not None:
                orphan_paths.append(fa.storage_rel_path)
                db.delete(fa)
    return orphan_paths


def _serialize_literature(db: Session, lit: Literature) -> LiteratureResponse:
    file_links = (
        db.execute(
            select(LiteratureFile, FileAsset)
            .join(FileAsset, FileAsset.id == LiteratureFile.file_asset_id)
            .where(LiteratureFile.literature_id == lit.id)
            .order_by(LiteratureFile.id.asc())
        )
        .all()
    )
    files = [
        FileAssetResponse(
            id=fa.id,
            original_filename=fa.original_filename,
            mime_type=fa.mime_type,
            detected_kind=fa.detected_kind,
            size_bytes=fa.size_bytes,
            sha256=fa.sha256,
            width=fa.width,
            height=fa.height,
            dpi=fa.dpi,
            exif_stripped=fa.exif_stripped,
            page_count=fa.page_count,
            role=lf.role,
            created_at=fa.created_at,
        )
        for lf, fa in file_links
    ]
    col_ids = list(
        db.execute(
            select(LiteratureCollection.collection_id).where(
                LiteratureCollection.literature_id == lit.id
            )
        )
        .scalars()
        .all()
    )
    tag_ids = list(
        db.execute(
            select(LiteratureTag.tag_id).where(LiteratureTag.literature_id == lit.id)
        )
        .scalars()
        .all()
    )
    return LiteratureResponse(
        id=lit.id,
        item_type=lit.item_type,
        title=lit.title,
        authors=list(lit.authors or []),
        year=lit.year,
        journal_or_venue=lit.journal_or_venue,
        volume=lit.volume,
        issue=lit.issue,
        pages=lit.pages,
        publisher=lit.publisher,
        doi=lit.doi,
        isbn=lit.isbn,
        url=lit.url,
        accessed_date=lit.accessed_date,
        abstract=lit.abstract,
        keywords=list(lit.keywords or []),
        language=lit.language,
        custom_metadata=dict(lit.custom_metadata or {}),
        csl_json=dict(lit.csl_json or {}),
        reading_status=lit.reading_status,
        importance=lit.importance,
        primary_file_id=lit.primary_file_id,
        snapshot_html_file_id=lit.snapshot_html_file_id,
        snapshot_fetched_at=lit.snapshot_fetched_at,
        has_full_text=bool((lit.full_text or "").strip() or (lit.snapshot_md or "").strip()),
        files=files,
        collection_ids=col_ids,
        tag_ids=tag_ids,
        version=lit.version,
        created_by=lit.created_by,
        updated_by=lit.updated_by,
        created_at=lit.created_at,
        updated_at=lit.updated_at,
    )


def _sync_collections_and_tags(
    db: Session,
    lit_id: str,
    collection_ids: list[str] | None,
    tag_ids: list[str] | None,
) -> None:
    if collection_ids is not None:
        existing = (
            db.execute(
                select(LiteratureCollection).where(LiteratureCollection.literature_id == lit_id)
            )
            .scalars()
            .all()
        )
        for row in existing:
            db.delete(row)
        db.flush()
        for cid in dict.fromkeys(collection_ids):
            if db.get(Collection, cid) is None:
                raise NotFoundError("分类文件夹", cid)
            db.add(LiteratureCollection(literature_id=lit_id, collection_id=cid))

    if tag_ids is not None:
        existing_tags = (
            db.execute(select(LiteratureTag).where(LiteratureTag.literature_id == lit_id))
            .scalars()
            .all()
        )
        for row in existing_tags:
            db.delete(row)
        db.flush()
        for tid in dict.fromkeys(tag_ids):
            if db.get(Tag, tid) is None:
                raise NotFoundError("标签", tid)
            db.add(LiteratureTag(literature_id=lit_id, tag_id=tid))


def _refresh_derived_fields(lit: Literature) -> None:
    lit.title_norm = normalize_title(lit.title)
    lit.first_author_norm = normalize_author(lit.authors[0]) if lit.authors else ""
    lit.csl_json = build_csl_json(
        lit_id=lit.id,
        item_type=lit.item_type,
        title=lit.title,
        authors=list(lit.authors or []),
        year=lit.year,
        journal_or_venue=lit.journal_or_venue,
        volume=lit.volume,
        issue=lit.issue,
        pages=lit.pages,
        publisher=lit.publisher,
        doi=lit.doi,
        isbn=lit.isbn,
        url=lit.url,
        accessed_date=lit.accessed_date,
        language=lit.language,
    )


def _dup_candidates_to_dict(cands: list[DuplicateCandidate]) -> list[dict[str, Any]]:
    return [
        {
            "literature_id": c.literature_id,
            "title": c.title,
            "authors": c.authors,
            "year": c.year,
            "doi": c.doi,
            "match_level": c.match_level,
            "similarity": c.similarity,
        }
        for c in cands
    ]


def _create_asset_row(
    blob: StoredBlobInfo,
    actor_name: str,
    page_count: int | None = None,
    asset_id: str | None = None,
) -> FileAsset:
    kwargs: dict[str, Any] = {
        "uuid_filename": blob.uuid_filename,
        "storage_rel_path": blob.storage_rel_path,
        "original_filename": blob.original_filename,
        "mime_type": blob.mime_type,
        "detected_kind": blob.detected_kind,
        "size_bytes": blob.size_bytes,
        "sha256": blob.sha256,
        "width": blob.width,
        "height": blob.height,
        "dpi": blob.dpi,
        "exif_stripped": blob.exif_stripped,
        "page_count": page_count,
        "created_by": actor_name,
    }
    if asset_id is not None:
        kwargs["id"] = asset_id
    return FileAsset(**kwargs)


def _extract_document(blob: StoredBlobInfo) -> ExtractedDocument:
    if blob.detected_kind == "pdf":
        return extract_pdf_metadata_and_text(blob.abs_path, blob.original_filename)
    if blob.detected_kind == "docx":
        return extract_docx_metadata_and_text(blob.abs_path, blob.original_filename)
    return ExtractedDocument(title=Path(blob.original_filename).stem)


def _persist_bib_records(
    db: Session,
    *,
    records: list[BibRecord],
    detected_format: str,
    on_duplicate: str,
    collection_ids: list[str],
    tag_ids: list[str],
    actor_name: str,
) -> BibliographyImportResult:
    imported_ids: list[str] = []
    merged_count = 0
    skipped_count = 0
    duplicate_matches: list[dict[str, Any]] = []

    for rec in records:
        dups = find_duplicates(
            db,
            doi=rec.doi,
            title=rec.title,
            authors=rec.authors,
            year=rec.year,
        )
        if dups and on_duplicate == "skip":
            skipped_count += 1
            duplicate_matches.append(
                {
                    "incoming_title": rec.title,
                    "existing": _dup_candidates_to_dict(dups[:3]),
                }
            )
            continue

        if dups and on_duplicate == "merge":
            target = db.get(Literature, dups[0].literature_id)
            if target is not None:
                if not target.authors and rec.authors:
                    target.authors = rec.authors
                if target.year is None and rec.year is not None:
                    target.year = rec.year
                if not target.journal_or_venue and rec.journal_or_venue:
                    target.journal_or_venue = rec.journal_or_venue
                if not target.volume and rec.volume:
                    target.volume = rec.volume
                if not target.issue and rec.issue:
                    target.issue = rec.issue
                if not target.pages and rec.pages:
                    target.pages = rec.pages
                if not target.publisher and rec.publisher:
                    target.publisher = rec.publisher
                if not target.doi and rec.doi:
                    target.doi = rec.doi
                if not target.isbn and rec.isbn:
                    target.isbn = rec.isbn
                if not target.url and rec.url:
                    target.url = rec.url
                if not target.accessed_date and rec.accessed_date:
                    target.accessed_date = rec.accessed_date[:32]
                if not target.abstract and rec.abstract:
                    target.abstract = rec.abstract
                if not target.keywords and rec.keywords:
                    target.keywords = rec.keywords
                target.version += 1
                target.updated_by = actor_name
                _refresh_derived_fields(target)
                db.flush()
                sync_literature_fts(db, target.id)
                merged_count += 1
                imported_ids.append(target.id)
                continue

        lit = Literature(
            item_type=rec.item_type,
            title=rec.title[:1000],
            authors=rec.authors,
            year=rec.year,
            journal_or_venue=rec.journal_or_venue[:500],
            volume=rec.volume[:64],
            issue=rec.issue[:64],
            pages=rec.pages[:64],
            publisher=rec.publisher[:300],
            doi=rec.doi[:256],
            isbn=rec.isbn[:64],
            url=rec.url[:2048],
            accessed_date=rec.accessed_date[:32],
            abstract=rec.abstract,
            keywords=rec.keywords,
            language=rec.language[:16],
            created_by=actor_name,
            updated_by=actor_name,
        )
        db.add(lit)
        db.flush()
        _refresh_derived_fields(lit)
        _sync_collections_and_tags(
            db,
            lit.id,
            collection_ids if collection_ids else None,
            tag_ids if tag_ids else None,
        )
        db.flush()
        sync_literature_fts(db, lit.id)
        imported_ids.append(lit.id)

    return BibliographyImportResult(
        detected_format=detected_format,
        total_parsed=len(records),
        imported_count=len(imported_ids) - merged_count,
        merged_count=merged_count,
        skipped_duplicates=skipped_count,
        imported_ids=imported_ids,
        duplicate_matches=duplicate_matches,
    )


@router.get("", response_model=LiteratureListResponse)
def list_literature(
    item_type: str | None = Query(default=None),
    collection_id: str | None = Query(default=None),
    tag_id: str | None = Query(default=None),
    reading_status: str | None = Query(default=None),
    year: int | None = Query(default=None, ge=YEAR_FILTER_MIN, le=YEAR_FILTER_MAX),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_PAGINATION_OFFSET),
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> LiteratureListResponse:
    with dbm.read_session() as db:
        stmt = select(Literature)
        count_stmt = select(func.count(Literature.id))

        if item_type:
            stmt = stmt.where(Literature.item_type == item_type)
            count_stmt = count_stmt.where(Literature.item_type == item_type)
        if reading_status:
            stmt = stmt.where(Literature.reading_status == reading_status)
            count_stmt = count_stmt.where(Literature.reading_status == reading_status)
        if year is not None:
            stmt = stmt.where(Literature.year == year)
            count_stmt = count_stmt.where(Literature.year == year)
        if collection_id:
            stmt = stmt.join(
                LiteratureCollection, LiteratureCollection.literature_id == Literature.id
            ).where(LiteratureCollection.collection_id == collection_id)
            count_stmt = count_stmt.join(
                LiteratureCollection, LiteratureCollection.literature_id == Literature.id
            ).where(LiteratureCollection.collection_id == collection_id)
        if tag_id:
            stmt = stmt.join(LiteratureTag, LiteratureTag.literature_id == Literature.id).where(
                LiteratureTag.tag_id == tag_id
            )
            count_stmt = count_stmt.join(
                LiteratureTag, LiteratureTag.literature_id == Literature.id
            ).where(LiteratureTag.tag_id == tag_id)

        total = int(db.execute(count_stmt).scalar() or 0)
        rows = (
            db.execute(stmt.order_by(Literature.updated_at.desc()).limit(limit).offset(offset))
            .scalars()
            .all()
        )
        items = [_serialize_literature(db, r) for r in rows]
    return LiteratureListResponse(total=total, items=items)


@router.post("/check-duplicate", response_model=DuplicateCheckResponse)
def check_duplicate(
    payload: DuplicateCheckRequest,
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> DuplicateCheckResponse:
    with dbm.read_session() as db:
        cands = find_duplicates(
            db,
            sha256=payload.sha256,
            doi=payload.doi,
            title=payload.title,
            authors=payload.authors,
            year=payload.year,
        )
    return DuplicateCheckResponse(
        has_duplicates=len(cands) > 0,
        candidates=[
            DuplicateItemResponse(
                literature_id=c.literature_id,
                title=c.title,
                authors=c.authors,
                year=c.year,
                doi=c.doi,
                match_level=c.match_level,
                similarity=c.similarity,
            )
            for c in cands
        ],
    )


@router.post("", response_model=LiteratureResponse, status_code=201)
def create_literature(
    payload: LiteratureCreate,
    response: Response,
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> LiteratureResponse:
    with dbm.write_session() as db:
        if payload.on_duplicate == "detect":
            dups = find_duplicates(
                db,
                doi=payload.doi,
                title=payload.title,
                authors=payload.authors,
                year=payload.year,
            )
            if dups:
                raise ConflictError(
                    "DUPLICATE_DETECTED",
                    "检测到疑似重复文献，请选择合并元数据或保留两份",
                    details={
                        "match_level": dups[0].match_level,
                        "candidates": _dup_candidates_to_dict(dups),
                        "suggested_actions": ["keep_both"],
                    },
                )

        lit = Literature(
            item_type=payload.item_type,
            title=payload.title.strip(),
            authors=[a.strip() for a in payload.authors if a.strip()],
            year=payload.year,
            journal_or_venue=payload.journal_or_venue.strip(),
            volume=payload.volume.strip(),
            issue=payload.issue.strip(),
            pages=payload.pages.strip(),
            publisher=payload.publisher.strip(),
            doi=payload.doi.strip(),
            isbn=payload.isbn.strip(),
            url=payload.url.strip(),
            accessed_date=payload.accessed_date.strip(),
            abstract=payload.abstract,
            keywords=[k.strip() for k in payload.keywords if k.strip()],
            language=payload.language.strip() or "zh",
            full_text=payload.full_text,
            custom_metadata=payload.custom_metadata,
            reading_status=payload.reading_status,
            importance=payload.importance,
            created_by=actor.actor,
            updated_by=actor.actor,
        )
        db.add(lit)
        db.flush()
        _refresh_derived_fields(lit)
        _sync_collections_and_tags(
            db,
            lit.id,
            payload.collection_ids if payload.collection_ids else None,
            payload.tag_ids if payload.tag_ids else None,
        )
        db.flush()
        sync_literature_fts(db, lit.id)
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="literature.create",
            resource_type="literature",
            resource_id=lit.id,
            detail={"item_type": lit.item_type, "title": lit.title[:120]},
        )
        result = _serialize_literature(db, lit)

    response.headers["ETag"] = format_etag(result.version)
    return result


@router.post("/upload", response_model=LiteratureResponse, status_code=201)
def upload_literature_file(
    response: Response,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    item_type: ItemType | None = Form(default=None),
    collection_ids: str | None = Form(default=None),
    tag_ids: str | None = Form(default=None),
    on_duplicate: Literal["detect", "keep_both", "merge", "replace"] = Form(default="detect"),
    target_literature_id: str | None = Form(default=None),
    target_version: int | None = Form(default=None, ge=1, le=MAX_RESOURCE_VERSION),
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> LiteratureResponse:
    try:
        blob = save_uploaded_file(file, settings)
    except (SecurityError, AppError) as exc:
        with dbm.write_session() as db:
            audit.log(
                db,
                actor=actor.actor,
                actor_type=actor.actor_type,
                client_ip=actor.client_ip,
                action="literature.upload",
                status="denied",
                detail={"code": exc.code, "filename": (file.filename or "")[:120]},
            )
        raise

    replaced_orphan_paths: list[str] = []
    try:
        try:
            extracted = _extract_document(blob)
        except (SecurityError, AppError) as exc:
            with dbm.write_session() as db:
                audit.log(
                    db,
                    actor=actor.actor,
                    actor_type=actor.actor_type,
                    client_ip=actor.client_ip,
                    action="literature.upload",
                    status="denied",
                    detail={"code": exc.code, "filename": blob.original_filename[:120]},
                )
            raise

        final_title = (title.strip() if title and title.strip() else extracted.title) or Path(
            blob.original_filename
        ).stem
        final_item_type = item_type or (
            "journal_article" if blob.detected_kind in ("pdf", "docx") else "other"
        )
        col_list = _parse_id_csv(collection_ids)
        tag_list = _parse_id_csv(tag_ids)

        dup_error: ConflictError | None = None
        result: LiteratureResponse | None = None
        with dbm.write_session() as db:
            if on_duplicate == "detect":
                dups = find_duplicates(
                    db,
                    sha256=blob.sha256,
                    doi=extracted.doi,
                    title=final_title,
                    authors=extracted.authors,
                    year=extracted.year,
                )
                if dups:
                    delete_blob_file(settings, blob.storage_rel_path)
                    audit.log(
                        db,
                        actor=actor.actor,
                        actor_type=actor.actor_type,
                        client_ip=actor.client_ip,
                        action="literature.upload",
                        status="duplicate_detected",
                        detail={
                            "match_level": dups[0].match_level,
                            "sha256": blob.sha256[:16],
                        },
                    )
                    dup_error = ConflictError(
                        "DUPLICATE_DETECTED",
                        "检测到重复文献（精确文件哈希或题名/DOI 相似命中），请选择合并元数据、替换文件或保留两份",
                        details={
                            "match_level": dups[0].match_level,
                            "candidates": _dup_candidates_to_dict(dups),
                            "suggested_actions": ["merge", "replace", "keep_both"],
                        },
                    )

            if dup_error is None and on_duplicate in ("merge", "replace"):
                if not target_literature_id:
                    delete_blob_file(settings, blob.storage_rel_path)
                    raise AppError(
                        400,
                        "TARGET_REQUIRED",
                        f"on_duplicate={on_duplicate} 时必须提供 target_literature_id",
                    )
                target = db.get(Literature, target_literature_id)
                if target is None:
                    delete_blob_file(settings, blob.storage_rel_path)
                    raise NotFoundError("目标文献", target_literature_id)
                verify_optimistic_lock(
                    body_version=target_version,
                    if_match=if_match,
                    current_version=target.version,
                    resource_type="literature",
                    resource_id=target.id,
                    current_state={
                        "title": target.title,
                        "primary_file_id": target.primary_file_id,
                        "version": target.version,
                        "updated_by": target.updated_by,
                    },
                )
                asset = _create_asset_row(blob, actor.actor, page_count=extracted.page_count)
                db.add(asset)
                db.flush()

                if on_duplicate == "replace":
                    old_primary_id = target.primary_file_id
                    old_primary_links = (
                        db.execute(
                            select(LiteratureFile).where(
                                LiteratureFile.literature_id == target.id,
                                (LiteratureFile.role == "primary")
                                | (
                                    (LiteratureFile.file_asset_id == old_primary_id)
                                    if old_primary_id is not None
                                    else False
                                ),
                            )
                        )
                        .scalars()
                        .all()
                    )
                    replaced_asset_ids: list[str] = [
                        lnk.file_asset_id for lnk in old_primary_links
                    ]
                    if old_primary_id and old_primary_id not in replaced_asset_ids:
                        replaced_asset_ids.append(old_primary_id)

                    target.primary_file_id = asset.id
                    for old_lnk in old_primary_links:
                        db.delete(old_lnk)
                    db.flush()

                    db.add(
                        LiteratureFile(
                            literature_id=target.id,
                            file_asset_id=asset.id,
                            role="primary",
                        )
                    )
                    db.flush()

                    replaced_orphan_paths = _collect_and_delete_unreferenced_assets(
                        db, [aid for aid in replaced_asset_ids if aid != asset.id]
                    )

                    if extracted.full_text:
                        target.full_text = extracted.full_text
                    if not target.authors and extracted.authors:
                        target.authors = extracted.authors
                    if target.year is None and extracted.year is not None:
                        target.year = extracted.year
                    if not target.doi and extracted.doi:
                        target.doi = extracted.doi
                    if not target.abstract and extracted.abstract:
                        target.abstract = extracted.abstract
                    if not target.keywords and extracted.keywords:
                        target.keywords = extracted.keywords
                else:
                    had_primary = target.primary_file_id is not None
                    db.add(
                        LiteratureFile(
                            literature_id=target.id,
                            file_asset_id=asset.id,
                            role="attachment" if had_primary else "primary",
                        )
                    )
                    if not had_primary:
                        target.primary_file_id = asset.id
                    if not target.authors and extracted.authors:
                        target.authors = extracted.authors
                    if target.year is None and extracted.year is not None:
                        target.year = extracted.year
                    if not target.doi and extracted.doi:
                        target.doi = extracted.doi
                    if not target.abstract and extracted.abstract:
                        target.abstract = extracted.abstract
                    if not target.keywords and extracted.keywords:
                        target.keywords = extracted.keywords
                    if not target.full_text and extracted.full_text:
                        target.full_text = extracted.full_text

                target.version += 1
                target.updated_by = actor.actor
                _refresh_derived_fields(target)
                db.flush()
                sync_literature_fts(db, target.id)
                audit.log(
                    db,
                    actor=actor.actor,
                    actor_type=actor.actor_type,
                    client_ip=actor.client_ip,
                    action=f"literature.upload.{on_duplicate}",
                    resource_type="literature",
                    resource_id=target.id,
                    detail={
                        "file_asset_id": asset.id,
                        "sha256": blob.sha256[:16],
                        "replaced_files_cleaned": len(replaced_orphan_paths),
                    },
                )
                result = _serialize_literature(db, target)
            elif dup_error is None:
                # Standard new literature creation
                asset = _create_asset_row(blob, actor.actor, page_count=extracted.page_count)
                db.add(asset)
                db.flush()

                lit = Literature(
                    item_type=final_item_type,
                    title=final_title[:1000],
                    authors=extracted.authors,
                    year=extracted.year,
                    doi=extracted.doi,
                    abstract=extracted.abstract,
                    keywords=extracted.keywords,
                    language=extracted.language,
                    full_text=extracted.full_text,
                    primary_file_id=asset.id,
                    created_by=actor.actor,
                    updated_by=actor.actor,
                )
                db.add(lit)
                db.flush()
                db.add(
                    LiteratureFile(
                        literature_id=lit.id,
                        file_asset_id=asset.id,
                        role="primary",
                    )
                )
                _refresh_derived_fields(lit)
                _sync_collections_and_tags(
                    db,
                    lit.id,
                    col_list if col_list else None,
                    tag_list if tag_list else None,
                )
                db.flush()
                sync_literature_fts(db, lit.id)
                audit.log(
                    db,
                    actor=actor.actor,
                    actor_type=actor.actor_type,
                    client_ip=actor.client_ip,
                    action="literature.upload",
                    resource_type="literature",
                    resource_id=lit.id,
                    detail={
                        "file_asset_id": asset.id,
                        "detected_kind": blob.detected_kind,
                        "size_bytes": blob.size_bytes,
                        "sha256": blob.sha256[:16],
                    },
                )
                result = _serialize_literature(db, lit)

        # Clean up replaced unreferenced physical blobs only AFTER DB commit succeeds
        for rel_path in replaced_orphan_paths:
            delete_blob_file(settings, rel_path)

        if dup_error is not None:
            raise dup_error
        if result is None:
            raise AppError(500, "UPLOAD_INTERNAL_ERROR", "文件上传状态异常")
        response.headers["ETag"] = format_etag(result.version)
        return result
    except Exception:
        # Avoid orphaned blob if DB persistence or parsing fails before commit
        if blob.abs_path.exists():
            # Only delete if no FileAsset points to this path
            with dbm.read_session() as rdb:
                exists = (
                    rdb.execute(
                        select(FileAsset.id).where(
                            FileAsset.storage_rel_path == blob.storage_rel_path
                        )
                    ).scalar_one_or_none()
                    is not None
                )
            if not exists:
                delete_blob_file(settings, blob.storage_rel_path)
        raise


@router.post("/upload/batch", response_model=AsyncTaskResponse, status_code=202)
def upload_literature_batch(
    request: Request,
    files: list[UploadFile] = File(...),
    on_duplicate: Literal["skip", "keep_both"] = Form(default="skip"),
    actor: ActorContext = Depends(require_scope("write")),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> AsyncTaskResponse:
    if not files:
        raise AppError(400, "NO_FILES", "请至少选择一个上传文件")

    staged_blobs: list[StoredBlobInfo] = []
    rejected: list[dict[str, str]] = []
    try:
        for f in files:
            try:
                staged_blobs.append(save_uploaded_file(f, settings))
            except (SecurityError, AppError) as exc:
                rejected.append(
                    {
                        "filename": (f.filename or "")[:120],
                        "error": exc.code,
                        "message": exc.message,
                    }
                )
            except Exception as exc:
                rejected.append(
                    {
                        "filename": (f.filename or "")[:120],
                        "error": "UPLOAD_FAILED",
                        "message": f"文件校验或暂存失败：{exc}",
                    }
                )
    except Exception:
        for b in staged_blobs:
            delete_blob_file(settings, b.storage_rel_path)
        raise

    tm: TaskManager = request.app.state.task_manager

    def _cleanup_unpersisted(persisted_paths: set[str]) -> None:
        for b in staged_blobs:
            if b.storage_rel_path not in persisted_paths:
                delete_blob_file(settings, b.storage_rel_path)

    def _run(_task_id: str, progress: ProgressCallback) -> dict[str, Any]:
        imported_ids: list[str] = []
        skipped: list[dict[str, Any]] = []
        batch_rejected: list[dict[str, str]] = list(rejected)
        persisted_paths: set[str] = set()
        total = max(len(staged_blobs), 1)
        try:
            for idx, blob in enumerate(staged_blobs, start=1):
                try:
                    extracted = _extract_document(blob)
                    final_title = extracted.title or Path(blob.original_filename).stem
                    with dbm.write_session() as db:
                        dups = find_duplicates(
                            db,
                            sha256=blob.sha256,
                            doi=extracted.doi,
                            title=final_title,
                            authors=extracted.authors,
                            year=extracted.year,
                        )
                        if dups and on_duplicate == "skip":
                            delete_blob_file(settings, blob.storage_rel_path)
                            skipped.append(
                                {
                                    "filename": blob.original_filename,
                                    "match_level": dups[0].match_level,
                                }
                            )
                        else:
                            asset = _create_asset_row(
                                blob, actor.actor, page_count=extracted.page_count
                            )
                            db.add(asset)
                            db.flush()
                            lit = Literature(
                                item_type="journal_article"
                                if blob.detected_kind in ("pdf", "docx")
                                else "other",
                                title=final_title[:1000],
                                authors=extracted.authors,
                                year=extracted.year,
                                doi=extracted.doi,
                                abstract=extracted.abstract,
                                keywords=extracted.keywords,
                                language=extracted.language,
                                full_text=extracted.full_text,
                                primary_file_id=asset.id,
                                created_by=actor.actor,
                                updated_by=actor.actor,
                            )
                            db.add(lit)
                            db.flush()
                            db.add(
                                LiteratureFile(
                                    literature_id=lit.id,
                                    file_asset_id=asset.id,
                                    role="primary",
                                )
                            )
                            _refresh_derived_fields(lit)
                            db.flush()
                            sync_literature_fts(db, lit.id)
                            imported_ids.append(lit.id)
                            persisted_paths.add(blob.storage_rel_path)
                except (SecurityError, AppError) as exc:
                    delete_blob_file(settings, blob.storage_rel_path)
                    batch_rejected.append(
                        {
                            "filename": blob.original_filename[:120],
                            "error": exc.code,
                            "message": exc.message,
                        }
                    )
                except Exception as exc:
                    delete_blob_file(settings, blob.storage_rel_path)
                    batch_rejected.append(
                        {
                            "filename": blob.original_filename[:120],
                            "error": "PARSE_FAILED",
                            "message": f"文档解析或入库失败：{exc}",
                        }
                    )
                progress(int(idx * 100 / total), f"批量导入解析中 ({idx}/{len(staged_blobs)})")

            with dbm.write_session() as db:
                audit.log(
                    db,
                    actor=actor.actor,
                    actor_type=actor.actor_type,
                    client_ip=actor.client_ip,
                    action="literature.upload.batch",
                    detail={
                        "imported": len(imported_ids),
                        "skipped": len(skipped),
                        "rejected": len(batch_rejected),
                    },
                )
            return {
                "imported_ids": imported_ids,
                "skipped_duplicates": skipped,
                "rejected_files": batch_rejected,
            }
        finally:
            _cleanup_unpersisted(persisted_paths)

    try:
        task = tm.enqueue(
            task_type="batch_upload",
            created_by=actor.actor,
            payload={"file_count": len(files)},
            handler=_run,
            initial_message=f"已受理 {len(files)} 个文件的批量导入任务",
            on_cancel=lambda: _cleanup_unpersisted(set()),
        )
    except Exception:
        _cleanup_unpersisted(set())
        raise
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


@router.post("/import/bibliography")
def import_bibliography_text(
    payload: BibliographyImportRequest,
    request: Request,
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
):
    detected_fmt, records = parse_bibliography(payload.content, fmt=payload.format)
    if not records:
        raise AppError(400, "EMPTY_BIBLIOGRAPHY", "未从题录文本中解析到有效文献条目")

    if payload.async_mode:
        tm: TaskManager = request.app.state.task_manager

        def _run(_task_id: str, progress: ProgressCallback) -> dict[str, Any]:
            progress(15, f"已解析 {len(records)} 条 {detected_fmt} 题录，开始写入")
            with dbm.write_session() as db:
                res = _persist_bib_records(
                    db,
                    records=records,
                    detected_format=detected_fmt,
                    on_duplicate=payload.on_duplicate,
                    collection_ids=payload.collection_ids,
                    tag_ids=payload.tag_ids,
                    actor_name=actor.actor,
                )
                audit.log(
                    db,
                    actor=actor.actor,
                    actor_type=actor.actor_type,
                    client_ip=actor.client_ip,
                    action="literature.import.bibliography",
                    detail={
                        "format": detected_fmt,
                        "parsed": res.total_parsed,
                        "imported": res.imported_count,
                    },
                )
            progress(100, "题录批量导入完成")
            return res.model_dump()

        task = tm.enqueue(
            task_type="bibliography_import",
            created_by=actor.actor,
            payload={"format": detected_fmt, "count": len(records)},
            handler=_run,
            initial_message=f"已提交 {len(records)} 条题录异步导入任务",
        )
        return JSONResponse(
            status_code=202,
            content=AsyncTaskResponse(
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
            ).model_dump(mode="json"),
        )

    with dbm.write_session() as db:
        res = _persist_bib_records(
            db,
            records=records,
            detected_format=detected_fmt,
            on_duplicate=payload.on_duplicate,
            collection_ids=payload.collection_ids,
            tag_ids=payload.tag_ids,
            actor_name=actor.actor,
        )
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="literature.import.bibliography",
            detail={
                "format": detected_fmt,
                "parsed": res.total_parsed,
                "imported": res.imported_count,
            },
        )
    return res


@router.post("/import/bibliography/file", response_model=BibliographyImportResult)
def import_bibliography_file(
    file: UploadFile = File(...),
    format: Literal["auto", "ris", "bibtex", "endnote", "noteexpress", "csl_json"] = Form(default="auto"),
    on_duplicate: Literal["skip", "keep_both", "merge"] = Form(default="skip"),
    collection_ids: str | None = Form(default=None),
    tag_ids: str | None = Form(default=None),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> BibliographyImportResult:
    raw = file.file.read(20 * 1024 * 1024 + 1)
    if len(raw) > 20 * 1024 * 1024:
        raise AppError(413, "FILE_TOO_LARGE", "题录文件体积不能超过 20MB")
    text_content = decode_text_bytes(raw)
    detected_fmt, records = parse_bibliography(
        text_content,
        fmt=format,
        filename=file.filename or "",
    )
    if not records:
        raise AppError(400, "EMPTY_BIBLIOGRAPHY", "未从题录文件中解析到有效文献条目")

    with dbm.write_session() as db:
        res = _persist_bib_records(
            db,
            records=records,
            detected_format=detected_fmt,
            on_duplicate=on_duplicate,
            collection_ids=_parse_id_csv(collection_ids),
            tag_ids=_parse_id_csv(tag_ids),
            actor_name=actor.actor,
        )
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="literature.import.bibliography_file",
            detail={
                "format": detected_fmt,
                "parsed": res.total_parsed,
                "imported": res.imported_count,
            },
        )
    return res


@dataclass
class _StagedWebSnapshot:
    snap: WebSnapshotResult
    lit_id: str
    staged_images: list[tuple[str, StoredBlobInfo]]
    html_asset_id: str
    html_blob: StoredBlobInfo
    created_blob_paths: list[str]


def _validate_collections_and_tags_exist(
    db: Session,
    collection_ids: list[str],
    tag_ids: list[str],
) -> None:
    for cid in dict.fromkeys(collection_ids):
        if db.get(Collection, cid) is None:
            raise NotFoundError("分类文件夹", cid)
    for tid in dict.fromkeys(tag_ids):
        if db.get(Tag, tid) is None:
            raise NotFoundError("标签", tid)


def _fetch_and_stage_web_snapshot(
    *,
    payload: WebSnapshotRequest,
    settings: Settings,
    transport=None,
) -> _StagedWebSnapshot:
    """Fetch remote webpage & stage local blobs completely OUTSIDE the global DB write lock."""
    snap = fetch_web_snapshot(
        payload.url,
        settings=settings,
        localize_images=payload.localize_images,
        transport=transport,
    )
    lit_id = str(uuid.uuid4())
    created_blob_paths: list[str] = []
    staged_images: list[tuple[str, StoredBlobInfo]] = []
    placeholder_to_local_url: dict[str, str] = {}
    html_body = snap.sanitized_html

    try:
        for idx, img in enumerate(snap.images):
            placeholder = f"https://local-snapshot.invalid/img/{idx}"
            try:
                img_blob = save_bytes_blob(
                    data=img.data,
                    original_filename=img.filename,
                    mime_type=img.mime_type,
                    detected_kind="image",
                    settings=settings,
                    strip_image_exif=True,
                )
            except (SecurityError, AppError, OSError):
                # Single broken subresource image degrades gracefully: omit from map so its src is stripped
                continue
            created_blob_paths.append(img_blob.storage_rel_path)
            img_asset_id = str(uuid.uuid4())
            staged_images.append((img_asset_id, img_blob))
            placeholder_to_local_url[placeholder] = f"/api/v1/literature/{lit_id}/files/{img_asset_id}"

        # Exact DOM attribute rewrite (avoids substring prefix collision like /img/1 vs /img/10..19)
        # and strips src from any unlocalized/broken/over-quota/external/relative <img>.
        expected_local_prefix = f"/api/v1/literature/{lit_id}/files/"
        soup = BeautifulSoup(html_body, "html.parser")
        for img_tag in soup.find_all("img"):
            raw_src = img_tag.get("src")
            src_str = str(raw_src).strip() if raw_src is not None else ""
            local_url = placeholder_to_local_url.get(src_str)
            if local_url and local_url.startswith(expected_local_prefix):
                img_tag["src"] = local_url
            else:
                img_tag.attrs.pop("src", None)
        html_body = str(soup)

        html_blob = save_bytes_blob(
            data=html_body.encode("utf-8"),
            original_filename="snapshot.html",
            mime_type="text/html",
            detected_kind="html_snapshot",
            settings=settings,
        )
        created_blob_paths.append(html_blob.storage_rel_path)
        html_asset_id = str(uuid.uuid4())
        return _StagedWebSnapshot(
            snap=snap,
            lit_id=lit_id,
            staged_images=staged_images,
            html_asset_id=html_asset_id,
            html_blob=html_blob,
            created_blob_paths=created_blob_paths,
        )
    except Exception:
        for rel_path in created_blob_paths:
            delete_blob_file(settings, rel_path)
        raise


def _persist_web_snapshot(
    db: Session,
    *,
    staged: _StagedWebSnapshot,
    payload: WebSnapshotRequest,
    actor: ActorContext,
    audit: AuditService,
) -> Literature:
    """Persist pre-fetched and pre-staged web snapshot inside a short DB write transaction."""
    snap = staged.snap
    lit = Literature(
        id=staged.lit_id,
        item_type="webpage",
        title=(payload.title.strip() if payload.title and payload.title.strip() else snap.title)[:1000],
        authors=snap.authors,
        year=snap.year,
        url=snap.final_url[:2048],
        accessed_date=snap.accessed_date,
        abstract=snap.abstract,
        language="zh" if re.search(r"[\u4e00-\u9fff]", snap.plain_text) else "en",
        full_text=snap.plain_text,
        snapshot_md=snap.markdown,
        snapshot_fetched_at=snap.fetched_at,
        created_by=actor.actor,
        updated_by=actor.actor,
    )
    db.add(lit)
    db.flush()

    for img_asset_id, img_blob in staged.staged_images:
        img_asset = _create_asset_row(img_blob, actor.actor, asset_id=img_asset_id)
        db.add(img_asset)
        db.flush()
        db.add(
            LiteratureFile(
                literature_id=lit.id,
                file_asset_id=img_asset.id,
                role="snapshot_image",
            )
        )

    html_asset = _create_asset_row(staged.html_blob, actor.actor, asset_id=staged.html_asset_id)
    db.add(html_asset)
    db.flush()
    db.add(
        LiteratureFile(
            literature_id=lit.id,
            file_asset_id=html_asset.id,
            role="snapshot_html",
        )
    )
    lit.snapshot_html_file_id = html_asset.id

    _refresh_derived_fields(lit)
    _sync_collections_and_tags(
        db,
        lit.id,
        payload.collection_ids if payload.collection_ids else None,
        payload.tag_ids if payload.tag_ids else None,
    )
    db.flush()
    sync_literature_fts(db, lit.id)
    audit.log(
        db,
        actor=actor.actor,
        actor_type=actor.actor_type,
        client_ip=actor.client_ip,
        action="literature.web_snapshot",
        resource_type="literature",
        resource_id=lit.id,
        detail={
            "url": snap.final_url[:200],
            "localized_images": len(staged.staged_images),
            "accessed_date": snap.accessed_date,
        },
    )
    return lit


@router.post("/web-snapshot", status_code=201)
def create_web_snapshot(
    payload: WebSnapshotRequest,
    request: Request,
    response: Response,
    actor: ActorContext = Depends(require_scope("write")),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
):
    with dbm.read_session() as db:
        if get_strict_offline_mode(db, settings):
            raise AppError(
                403,
                "STRICT_OFFLINE_MODE",
                "当前已开启「严格离线模式」，禁止主动对外抓取网页快照",
            )

    # Always run SSRF check synchronously before returning or enqueuing
    try:
        validate_ssrf_url(payload.url)
    except (SecurityError, AppError) as exc:
        with dbm.write_session() as db:
            audit.log(
                db,
                actor=actor.actor,
                actor_type=actor.actor_type,
                client_ip=actor.client_ip,
                action="literature.web_snapshot",
                status="denied",
                detail={"code": exc.code, "url": payload.url[:200]},
            )
        raise

    # Pre-validate referenced collections/tags and optional URL duplicate before slow network I/O
    with dbm.read_session() as db:
        _validate_collections_and_tags_exist(db, payload.collection_ids, payload.tag_ids)
        if payload.on_duplicate == "detect":
            target_norm_url = _normalize_url(payload.url)
            existing_web = (
                db.execute(select(Literature).where(Literature.url != ""))
                .scalars()
                .all()
            )
            matched = [
                {
                    "literature_id": row.id,
                    "title": row.title,
                    "url": row.url,
                    "accessed_date": row.accessed_date,
                    "match_level": "exact_url",
                    "similarity": 1.0,
                }
                for row in existing_web
                if _normalize_url(row.url) == target_norm_url
            ]
        else:
            matched = []

    if matched:
        raise ConflictError(
            "DUPLICATE_DETECTED",
            "该网页链接已存在离线快照归档，如需再次抓取请设置 on_duplicate=keep_both",
            details={
                "match_level": "exact_url",
                "candidates": matched,
                "suggested_actions": ["keep_both"],
            },
        )

    custom_transport = getattr(request.app.state, "web_snapshot_transport", None)

    if payload.async_mode:
        tm: TaskManager = request.app.state.task_manager

        def _run(_task_id: str, progress: ProgressCallback) -> dict[str, Any]:
            progress(20, "正在安全抓取网页与离线快照")
            staged = _fetch_and_stage_web_snapshot(
                payload=payload,
                settings=settings,
                transport=custom_transport,
            )
            progress(80, "网页抓取完成，正在写入文献库与索引")
            try:
                with dbm.write_session() as db:
                    lit = _persist_web_snapshot(
                        db,
                        staged=staged,
                        payload=payload,
                        actor=actor,
                        audit=audit,
                    )
                    lit_id = lit.id
                    lit_title = lit.title
            except Exception:
                for rel_path in staged.created_blob_paths:
                    delete_blob_file(settings, rel_path)
                raise
            progress(100, "网页离线快照抓取完成")
            return {"literature_id": lit_id, "title": lit_title}

        task = tm.enqueue(
            task_type="web_snapshot",
            created_by=actor.actor,
            payload={"url": payload.url[:200]},
            handler=_run,
            initial_message="已提交网页离线快照异步抓取任务",
        )
        return JSONResponse(
            status_code=202,
            content=AsyncTaskResponse(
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
            ).model_dump(mode="json"),
        )

    try:
        staged = _fetch_and_stage_web_snapshot(
            payload=payload,
            settings=settings,
            transport=custom_transport,
        )
        try:
            with dbm.write_session() as db:
                lit = _persist_web_snapshot(
                    db,
                    staged=staged,
                    payload=payload,
                    actor=actor,
                    audit=audit,
                )
                result = _serialize_literature(db, lit)
        except Exception:
            for rel_path in staged.created_blob_paths:
                delete_blob_file(settings, rel_path)
            raise
    except (SecurityError, AppError) as exc:
        with dbm.write_session() as db:
            audit.log(
                db,
                actor=actor.actor,
                actor_type=actor.actor_type,
                client_ip=actor.client_ip,
                action="literature.web_snapshot",
                status="denied",
                detail={"code": exc.code, "url": payload.url[:200]},
            )
        raise

    response.headers["ETag"] = format_etag(result.version)
    return result


@router.get("/{literature_id}", response_model=LiteratureResponse)
def get_literature(
    literature_id: str,
    response: Response,
    _actor: ActorContext = Depends(require_scope("read")),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> LiteratureResponse:
    with dbm.read_session() as db:
        lit = db.get(Literature, literature_id)
        if lit is None:
            raise NotFoundError("文献", literature_id)
        result = _serialize_literature(db, lit)
    response.headers["ETag"] = format_etag(result.version)
    return result


@router.patch("/{literature_id}", response_model=LiteratureResponse)
def update_literature(
    literature_id: str,
    payload: LiteratureUpdate,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> LiteratureResponse:
    with dbm.write_session() as db:
        lit = db.get(Literature, literature_id)
        if lit is None:
            raise NotFoundError("文献", literature_id)
        verify_optimistic_lock(
            body_version=payload.version,
            if_match=if_match,
            current_version=lit.version,
            resource_type="literature",
            resource_id=lit.id,
            current_state={
                "title": lit.title,
                "authors": lit.authors,
                "year": lit.year,
                "reading_status": lit.reading_status,
                "version": lit.version,
                "updated_by": lit.updated_by,
            },
        )

        fields = payload.model_fields_set
        if "item_type" in fields and payload.item_type is not None:
            lit.item_type = payload.item_type
        if "title" in fields and payload.title is not None:
            lit.title = payload.title.strip()
        if "authors" in fields and payload.authors is not None:
            lit.authors = [a.strip() for a in payload.authors if a.strip()]
        if "year" in fields:
            lit.year = payload.year
        if "journal_or_venue" in fields and payload.journal_or_venue is not None:
            lit.journal_or_venue = payload.journal_or_venue.strip()
        if "volume" in fields and payload.volume is not None:
            lit.volume = payload.volume.strip()
        if "issue" in fields and payload.issue is not None:
            lit.issue = payload.issue.strip()
        if "pages" in fields and payload.pages is not None:
            lit.pages = payload.pages.strip()
        if "publisher" in fields and payload.publisher is not None:
            lit.publisher = payload.publisher.strip()
        if "doi" in fields and payload.doi is not None:
            lit.doi = payload.doi.strip()
        if "isbn" in fields and payload.isbn is not None:
            lit.isbn = payload.isbn.strip()
        if "url" in fields and payload.url is not None:
            lit.url = payload.url.strip()
        if "accessed_date" in fields and payload.accessed_date is not None:
            lit.accessed_date = payload.accessed_date.strip()
        if "abstract" in fields and payload.abstract is not None:
            lit.abstract = payload.abstract
        if "keywords" in fields and payload.keywords is not None:
            lit.keywords = [k.strip() for k in payload.keywords if k.strip()]
        if "language" in fields and payload.language is not None:
            lit.language = payload.language.strip()
        if "custom_metadata" in fields and payload.custom_metadata is not None:
            lit.custom_metadata = payload.custom_metadata
        if "reading_status" in fields and payload.reading_status is not None:
            lit.reading_status = payload.reading_status
        if "importance" in fields and payload.importance is not None:
            lit.importance = payload.importance

        if "collection_ids" in fields or "tag_ids" in fields:
            _sync_collections_and_tags(
                db,
                lit.id,
                payload.collection_ids if "collection_ids" in fields else None,
                payload.tag_ids if "tag_ids" in fields else None,
            )

        lit.version += 1
        lit.updated_by = actor.actor
        _refresh_derived_fields(lit)
        db.flush()
        sync_literature_fts(db, lit.id)
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="literature.update",
            resource_type="literature",
            resource_id=lit.id,
            detail={"version": lit.version},
        )
        result = _serialize_literature(db, lit)

    response.headers["ETag"] = format_etag(result.version)
    return result


@router.delete("/{literature_id}")
def delete_literature(
    literature_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    actor: ActorContext = Depends(require_scope("write")),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, str]:
    orphan_paths: list[str] = []
    with dbm.write_session() as db:
        lit = db.get(Literature, literature_id)
        if lit is None:
            raise NotFoundError("文献", literature_id)
        if if_match is not None:
            verify_optimistic_lock(
                body_version=None,
                if_match=if_match,
                current_version=lit.version,
                resource_type="literature",
                resource_id=lit.id,
            )

        asset_ids = list(
            db.execute(
                select(LiteratureFile.file_asset_id).where(
                    LiteratureFile.literature_id == literature_id
                )
            )
            .scalars()
            .all()
        )
        lit.primary_file_id = None
        lit.snapshot_html_file_id = None
        db.delete(lit)
        db.flush()
        delete_literature_fts(db, literature_id)
        orphan_paths = _collect_and_delete_unreferenced_assets(db, asset_ids)

        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="literature.delete",
            resource_type="literature",
            resource_id=literature_id,
        )

    for rel_path in orphan_paths:
        delete_blob_file(settings, rel_path)
    return {"status": "deleted", "id": literature_id}


@router.get("/{literature_id}/files/{file_id}")
def stream_literature_file(
    literature_id: str,
    file_id: str,
    range_header: str | None = Header(default=None, alias="Range"),
    _actor: ActorContext = Depends(require_scope("read")),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
):
    with dbm.read_session() as db:
        link = db.execute(
            select(LiteratureFile).where(
                LiteratureFile.literature_id == literature_id,
                LiteratureFile.file_asset_id == file_id,
            )
        ).scalar_one_or_none()
        if link is None:
            raise NotFoundError("文献附件", file_id)
        asset = db.get(FileAsset, file_id)
        if asset is None:
            raise NotFoundError("文件资产", file_id)

    abs_path = resolve_blob_path(settings, asset.storage_rel_path)
    if not abs_path.exists() or not abs_path.is_file():
        raise NotFoundError("物理文件", file_id)

    file_size = abs_path.stat().st_size
    encoded_name = quote(asset.original_filename)
    headers: dict[str, str] = {
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=300",
    }

    # Prevent stored XSS for SVG / HTML assets
    if asset.mime_type in ("image/svg+xml", "text/html"):
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded_name}"
    else:
        headers["Content-Disposition"] = f"inline; filename*=UTF-8''{encoded_name}"

    if range_header:
        m = RANGE_RE.match(range_header.strip())
        if not m:
            raise AppError(
                416,
                "INVALID_RANGE",
                "无效的 HTTP Range 请求头",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        start_s, end_s = m.group(1), m.group(2)
        if not start_s and not end_s:
            raise AppError(
                416,
                "INVALID_RANGE",
                "无效的 HTTP Range 请求头",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        if file_size == 0:
            raise AppError(
                416,
                "RANGE_NOT_SATISFIABLE",
                "请求的字节区间超出文件大小",
                headers={"Content-Range": "bytes */0"},
            )
        if start_s:
            try:
                start = int(start_s)
                req_end = int(end_s) if end_s else file_size - 1
            except ValueError as exc:
                raise AppError(
                    416,
                    "RANGE_NOT_SATISFIABLE",
                    "请求的字节区间超出文件大小",
                    headers={"Content-Range": f"bytes */{file_size}"},
                ) from exc
            if start >= file_size or req_end < start:
                raise AppError(
                    416,
                    "RANGE_NOT_SATISFIABLE",
                    "请求的字节区间超出文件大小",
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            # RFC 9110 §14.1.2: clamp end to file_size - 1 when start < file_size <= end
            end = min(req_end, file_size - 1)
        else:
            try:
                suffix = int(end_s)
            except ValueError as exc:
                raise AppError(
                    416,
                    "RANGE_NOT_SATISFIABLE",
                    "请求的字节区间超出文件大小",
                    headers={"Content-Range": f"bytes */{file_size}"},
                ) from exc
            if suffix <= 0:
                raise AppError(
                    416,
                    "RANGE_NOT_SATISFIABLE",
                    "请求的字节区间超出文件大小",
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            start = max(0, file_size - suffix)
            end = file_size - 1

        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        headers["Content-Length"] = str(end - start + 1)
        return StreamingResponse(
            iter_file_range(abs_path, start, end),
            status_code=206,
            media_type=asset.mime_type,
            headers=headers,
        )

    headers["Content-Length"] = str(file_size)
    return StreamingResponse(
        iter_file_range(abs_path, 0, max(0, file_size - 1)),
        status_code=200,
        media_type=asset.mime_type,
        headers=headers,
    )


@router.get("/{literature_id}/snapshot")
def get_web_snapshot(
    literature_id: str,
    format: Literal["json", "html"] = Query(default="json"),
    _actor: ActorContext = Depends(require_scope("read")),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
):
    with dbm.read_session() as db:
        lit = db.get(Literature, literature_id)
        if lit is None:
            raise NotFoundError("文献", literature_id)
        if not lit.snapshot_html_file_id and not lit.snapshot_md:
            raise NotFoundError("网页离线快照", literature_id)
        html_asset = (
            db.get(FileAsset, lit.snapshot_html_file_id) if lit.snapshot_html_file_id else None
        )

    if format == "html":
        if html_asset is None:
            raise NotFoundError("网页快照 HTML", literature_id)
        abs_path = resolve_blob_path(settings, html_asset.storage_rel_path)
        fragment = abs_path.read_text(encoding="utf-8", errors="replace")
        safe_doc = (
            "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<meta name='referrer' content='no-referrer'>"
            "<style>body{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;line-height:1.7;color:#111}img{max-width:100%;height:auto}</style>"
            f"</head><body>{fragment}</body></html>"
        )
        return HTMLResponse(
            content=safe_doc,
            headers={
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'none'; object-src 'none'; "
                    "base-uri 'none'; form-action 'none'; frame-ancestors 'self'; "
                    "img-src 'self'; style-src 'unsafe-inline'; sandbox allow-same-origin"
                ),
                "X-Content-Type-Options": "nosniff",
            },
        )

    return {
        "literature_id": lit.id,
        "title": lit.title,
        "url": lit.url,
        "accessed_date": lit.accessed_date,
        "fetched_at": lit.snapshot_fetched_at,
        "markdown": lit.snapshot_md,
        "html_snapshot_url": f"/api/v1/literature/{lit.id}/snapshot?format=html"
        if lit.snapshot_html_file_id
        else None,
    }
