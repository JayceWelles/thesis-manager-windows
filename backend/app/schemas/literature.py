"""Schemas for literature, files, collections, tags, notes, PDF annotations, dedup, and snapshots."""

from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.core.input_safety import (
    MAX_PAGE_NUMBER,
    MAX_RESOURCE_VERSION,
    SORT_ORDER_MAX,
    SORT_ORDER_MIN,
    SURROGATE_ERROR_MESSAGE,
    YEAR_FILTER_MAX,
    YEAR_FILTER_MIN,
    InvalidPortError,
    contains_lone_surrogate,
    safe_port,
    safe_urlparse,
)
from app.schemas.base import SafeRequestModel

_URL_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def _ensure_finite_json_values(val: Any, _depth: int = 0) -> None:
    """Validate free-form JSON (custom_metadata) so it can always be stored and serialized safely.

    * Reject non-finite floats (NaN / Infinity).
    * Reaudit4 M-03: reject lone UTF-16 surrogates (U+D800..U+DFFF) in any dict key or string
      value; they survive ``dict[str, Any]`` validation, would be committed via ``json.dumps``
      (ensure_ascii) and then poison every later response serialization.
    """
    if _depth > 64:
        raise ValueError("custom_metadata 嵌套层级过深")
    if isinstance(val, float) and not math.isfinite(val):
        raise ValueError("custom_metadata 不能包含 NaN 或 Infinity 数值")
    if isinstance(val, str):
        if contains_lone_surrogate(val):
            raise ValueError(SURROGATE_ERROR_MESSAGE)
    elif isinstance(val, dict):
        for k, v in val.items():
            if isinstance(k, str) and contains_lone_surrogate(k):
                raise ValueError(SURROGATE_ERROR_MESSAGE)
            _ensure_finite_json_values(v, _depth + 1)
    elif isinstance(val, (list, tuple)):
        for item in val:
            _ensure_finite_json_values(item, _depth + 1)


def _validate_literature_url(v: str | None) -> str | None:
    """Reaudit4 M-01: reject URLs that urllib cannot parse (unbalanced brackets / bad port) or
    that contain ASCII control characters, so dirty URLs never enter the library."""
    if v is None:
        return v
    raw = v.strip()
    if not raw:
        return v
    if _URL_CONTROL_CHAR_RE.search(raw):
        raise ValueError("URL 不能包含控制字符")
    parsed = safe_urlparse(raw)
    if parsed is None:
        raise ValueError("URL 格式非法（主机名方括号不匹配或无法解析）")
    try:
        safe_port(parsed)
    except InvalidPortError as exc:
        raise ValueError("URL 端口非法（非数字或超出 0-65535 范围）") from exc
    return v

StrippedCollectionName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
StrippedTagName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
StrippedLiteratureTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
StrippedNoteContent = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200000)]

ItemType = Literal[
    "journal_article",
    "thesis",
    "book",
    "conference",
    "report",
    "webpage",
    "policy_doc",
    "interview",
    "case_archive",
    "other",
]
ReadingStatus = Literal["unread", "skimming", "deep_read", "cited"]


class FileAssetResponse(BaseModel):
    id: str
    original_filename: str
    mime_type: str
    detected_kind: str
    size_bytes: int
    sha256: str
    width: int | None = None
    height: int | None = None
    dpi: int | None = None
    exif_stripped: bool = False
    page_count: int | None = None
    role: str = "primary"
    created_at: datetime


class CollectionCreate(SafeRequestModel):
    name: StrippedCollectionName
    parent_id: str | None = None
    description: str = Field(default="", max_length=2000)
    sort_order: int = Field(default=0, ge=SORT_ORDER_MIN, le=SORT_ORDER_MAX)


class CollectionUpdate(SafeRequestModel):
    version: int | None = Field(default=None, ge=1, le=MAX_RESOURCE_VERSION)
    name: StrippedCollectionName | None = None
    parent_id: str | None = None
    description: str | None = Field(default=None, max_length=2000)
    sort_order: int | None = Field(default=None, ge=SORT_ORDER_MIN, le=SORT_ORDER_MAX)


class CollectionResponse(BaseModel):
    id: str
    name: str
    parent_id: str | None
    description: str
    sort_order: int
    version: int
    created_at: datetime
    updated_at: datetime


class TagCreate(SafeRequestModel):
    name: StrippedTagName
    color: str = Field(default="#3b82f6", max_length=32)


class TagUpdate(SafeRequestModel):
    version: int | None = Field(default=None, ge=1, le=MAX_RESOURCE_VERSION)
    name: StrippedTagName | None = None
    color: str | None = Field(default=None, max_length=32)


class TagResponse(BaseModel):
    id: str
    name: str
    color: str
    version: int
    created_at: datetime
    updated_at: datetime


class LiteratureCreate(SafeRequestModel):
    item_type: ItemType = "journal_article"
    title: StrippedLiteratureTitle
    authors: list[str] = Field(default_factory=list)
    year: int | None = Field(default=None, ge=1800, le=2100)
    journal_or_venue: str = Field(default="", max_length=500)
    volume: str = Field(default="", max_length=64)
    issue: str = Field(default="", max_length=64)
    pages: str = Field(default="", max_length=64)
    publisher: str = Field(default="", max_length=300)
    doi: str = Field(default="", max_length=256)
    isbn: str = Field(default="", max_length=64)
    url: str = Field(default="", max_length=2048)
    accessed_date: str = Field(default="", max_length=32)
    abstract: str = Field(default="", max_length=20000)
    keywords: list[str] = Field(default_factory=list)
    language: str = Field(default="zh", max_length=16)
    full_text: str = Field(default="")
    custom_metadata: dict[str, Any] = Field(default_factory=dict)
    reading_status: ReadingStatus = "unread"
    importance: int = Field(default=0, ge=0, le=5)
    collection_ids: list[str] = Field(default_factory=list)
    tag_ids: list[str] = Field(default_factory=list)
    on_duplicate: Literal["detect", "keep_both"] = "detect"

    @field_validator("custom_metadata")
    @classmethod
    def validate_custom_metadata_finite(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_json_values(v)
        return v

    @field_validator("url")
    @classmethod
    def validate_url_parseable(cls, v: str) -> str:
        return _validate_literature_url(v) or ""


class LiteratureUpdate(SafeRequestModel):
    version: int | None = Field(default=None, ge=1, le=MAX_RESOURCE_VERSION)
    item_type: ItemType | None = None
    title: StrippedLiteratureTitle | None = None
    authors: list[str] | None = None
    year: int | None = Field(default=None, ge=1800, le=2100)
    journal_or_venue: str | None = Field(default=None, max_length=500)
    volume: str | None = Field(default=None, max_length=64)
    issue: str | None = Field(default=None, max_length=64)
    pages: str | None = Field(default=None, max_length=64)
    publisher: str | None = Field(default=None, max_length=300)
    doi: str | None = Field(default=None, max_length=256)
    isbn: str | None = Field(default=None, max_length=64)
    url: str | None = Field(default=None, max_length=2048)
    accessed_date: str | None = Field(default=None, max_length=32)
    abstract: str | None = Field(default=None, max_length=20000)
    keywords: list[str] | None = None
    language: str | None = Field(default=None, max_length=16)
    custom_metadata: dict[str, Any] | None = None
    reading_status: ReadingStatus | None = None
    importance: int | None = Field(default=None, ge=0, le=5)
    collection_ids: list[str] | None = None
    tag_ids: list[str] | None = None

    @field_validator("custom_metadata")
    @classmethod
    def validate_custom_metadata_finite(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None:
            _ensure_finite_json_values(v)
        return v

    @field_validator("url")
    @classmethod
    def validate_url_parseable(cls, v: str | None) -> str | None:
        return _validate_literature_url(v)


class LiteratureResponse(BaseModel):
    id: str
    item_type: str
    title: str
    authors: list[str]
    year: int | None
    journal_or_venue: str
    volume: str
    issue: str
    pages: str
    publisher: str
    doi: str
    isbn: str
    url: str
    accessed_date: str
    abstract: str
    keywords: list[str]
    language: str
    custom_metadata: dict[str, Any]
    csl_json: dict[str, Any]
    reading_status: str
    importance: int
    primary_file_id: str | None
    snapshot_html_file_id: str | None
    snapshot_fetched_at: datetime | None
    has_full_text: bool
    files: list[FileAssetResponse] = Field(default_factory=list)
    collection_ids: list[str] = Field(default_factory=list)
    tag_ids: list[str] = Field(default_factory=list)
    version: int
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime


class LiteratureListResponse(BaseModel):
    total: int
    items: list[LiteratureResponse]


class DuplicateCheckRequest(SafeRequestModel):
    sha256: str | None = None
    doi: str = ""
    title: str = ""
    authors: list[str] = Field(default_factory=list)
    year: int | None = Field(default=None, ge=YEAR_FILTER_MIN, le=YEAR_FILTER_MAX)


class DuplicateItemResponse(BaseModel):
    literature_id: str
    title: str
    authors: list[str]
    year: int | None
    doi: str
    match_level: str
    similarity: float


class DuplicateCheckResponse(BaseModel):
    has_duplicates: bool
    candidates: list[DuplicateItemResponse]


class BibliographyImportRequest(SafeRequestModel):
    content: str = Field(min_length=1, max_length=20 * 1024 * 1024)
    format: Literal["auto", "ris", "bibtex", "endnote", "noteexpress", "csl_json"] = "auto"
    on_duplicate: Literal["skip", "keep_both", "merge"] = "skip"
    collection_ids: list[str] = Field(default_factory=list)
    tag_ids: list[str] = Field(default_factory=list)
    async_mode: bool = False


class BibliographyImportResult(BaseModel):
    detected_format: str
    total_parsed: int
    imported_count: int
    merged_count: int
    skipped_duplicates: int
    imported_ids: list[str]
    duplicate_matches: list[dict[str, Any]] = Field(default_factory=list)


class WebSnapshotRequest(SafeRequestModel):
    url: str = Field(min_length=8, max_length=2048)
    title: str | None = Field(default=None, max_length=1000)
    collection_ids: list[str] = Field(default_factory=list)
    tag_ids: list[str] = Field(default_factory=list)
    localize_images: bool = True
    on_duplicate: Literal["keep_both", "detect"] = "keep_both"
    async_mode: bool = False


class NoteCreate(SafeRequestModel):
    title: str = Field(default="", max_length=300)
    content: StrippedNoteContent
    note_type: Literal["summary", "review_matrix", "excerpt", "general"] = "general"


class NoteUpdate(SafeRequestModel):
    version: int | None = Field(default=None, ge=1, le=MAX_RESOURCE_VERSION)
    title: str | None = Field(default=None, max_length=300)
    content: StrippedNoteContent | None = None
    note_type: Literal["summary", "review_matrix", "excerpt", "general"] | None = None


class NoteResponse(BaseModel):
    id: str
    literature_id: str
    title: str
    content: str
    note_type: str
    version: int
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime


class AnnotationRect(SafeRequestModel):
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)


class AnnotationCreate(SafeRequestModel):
    file_asset_id: str | None = None
    page_number: int = Field(ge=1, le=MAX_PAGE_NUMBER)
    rects: list[AnnotationRect] = Field(min_length=1)
    quoted_text: str = Field(default="", max_length=20000)
    comment: str = Field(default="", max_length=20000)
    color: str = Field(default="yellow", max_length=32)


class AnnotationUpdate(SafeRequestModel):
    version: int | None = Field(default=None, ge=1, le=MAX_RESOURCE_VERSION)
    rects: list[AnnotationRect] | None = Field(default=None, min_length=1)
    quoted_text: str | None = Field(default=None, max_length=20000)
    comment: str | None = Field(default=None, max_length=20000)
    color: str | None = Field(default=None, max_length=32)


class AnnotationResponse(BaseModel):
    id: str
    literature_id: str
    file_asset_id: str | None
    page_number: int
    rects: list[AnnotationRect]
    quoted_text: str
    comment: str
    color: str
    version: int
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime
