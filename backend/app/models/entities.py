"""SQLAlchemy ORM models for Phase 1 core domain, security, and async tasks."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    """Local primary account (no default password; created via localhost setup wizard)."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="owner")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    password_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    api_tokens: Mapped[list["ApiToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserSession(Base):
    """Server-side stateful session for HttpOnly Cookie auth & instant global revocation."""

    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    client_ip: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    user_agent: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(back_populates="sessions")


class ApiToken(Base):
    """Revocable Scoped API Token for dual-identity actors (e.g. agent)."""

    __tablename__ = "api_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_label: Mapped[str] = mapped_column(String(64), nullable=False, default="agent")
    token_prefix: Mapped[str] = mapped_column(String(32), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    scopes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=lambda: ["read", "write"])
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped["User"] = relationship(back_populates="api_tokens")


class LoginRateLimit(Base):
    """Persistent login brute-force tracker with exponential backoff."""

    __tablename__ = "login_rate_limits"

    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_failure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SystemSetting(Base):
    """Key-value runtime settings (strict_offline_mode, etc. - never data_dir via Web API)."""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Collection(Base):
    """Hierarchical folders / project groupings for literature."""

    __tablename__ = "collections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("collections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Tag(Base):
    """Flat tags for cross-cutting literature categorization."""

    __tablename__ = "tags"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    color: Mapped[str] = mapped_column(String(32), nullable=False, default="#3b82f6")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class FileAsset(Base):
    """UUID-sharded physical file metadata stored under DATA_DIR/blobs/ab/cd/<uuid>."""

    __tablename__ = "file_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    uuid_filename: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    storage_rel_path: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    detected_kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dpi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    exif_stripped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Literature(Base):
    """Core academic / policy / interview / case / web literature record with optimistic locking."""

    __tablename__ = "literature"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    item_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="journal_article", index=True
    )
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    title_norm: Mapped[str] = mapped_column(String(1000), nullable=False, default="", index=True)
    authors: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    first_author_norm: Mapped[str] = mapped_column(String(256), nullable=False, default="", index=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    journal_or_venue: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    volume: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    issue: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    pages: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    publisher: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    doi: Mapped[str] = mapped_column(String(256), nullable=False, default="", index=True)
    isbn: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    url: Mapped[str] = mapped_column(String(2048), nullable=False, default="")
    accessed_date: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    abstract: Mapped[str] = mapped_column(Text, nullable=False, default="")
    keywords: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="zh")
    full_text: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # MPA custom metadata (policy_doc / interview / case_archive / review_matrix)
    custom_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    csl_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    reading_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unread", index=True
    )
    importance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    primary_file_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("file_assets.id", ondelete="SET NULL"), nullable=True
    )
    snapshot_html_file_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("file_assets.id", ondelete="SET NULL"), nullable=True
    )
    snapshot_md: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    primary_file: Mapped["FileAsset | None"] = relationship(foreign_keys=[primary_file_id])
    snapshot_html_file: Mapped["FileAsset | None"] = relationship(
        foreign_keys=[snapshot_html_file_id]
    )
    file_links: Mapped[list["LiteratureFile"]] = relationship(
        back_populates="literature", cascade="all, delete-orphan"
    )
    collection_links: Mapped[list["LiteratureCollection"]] = relationship(
        back_populates="literature", cascade="all, delete-orphan"
    )
    tag_links: Mapped[list["LiteratureTag"]] = relationship(
        back_populates="literature", cascade="all, delete-orphan"
    )
    notes: Mapped[list["LiteratureNote"]] = relationship(
        back_populates="literature", cascade="all, delete-orphan"
    )
    annotations: Mapped[list["PdfAnnotation"]] = relationship(
        back_populates="literature", cascade="all, delete-orphan"
    )


class LiteratureFile(Base):
    __tablename__ = "literature_files"
    __table_args__ = (
        UniqueConstraint("literature_id", "file_asset_id", name="uq_lit_file_asset"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    literature_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("literature.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_asset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("file_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="attachment")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    literature: Mapped["Literature"] = relationship(back_populates="file_links")
    file_asset: Mapped["FileAsset"] = relationship()


class LiteratureCollection(Base):
    __tablename__ = "literature_collections"
    __table_args__ = (
        UniqueConstraint("literature_id", "collection_id", name="uq_lit_collection"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    literature_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("literature.id", ondelete="CASCADE"), nullable=False, index=True
    )
    collection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("collections.id", ondelete="CASCADE"), nullable=False, index=True
    )

    literature: Mapped["Literature"] = relationship(back_populates="collection_links")
    collection: Mapped["Collection"] = relationship()


class LiteratureTag(Base):
    __tablename__ = "literature_tags"
    __table_args__ = (UniqueConstraint("literature_id", "tag_id", name="uq_lit_tag"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    literature_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("literature.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tag_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tags.id", ondelete="CASCADE"), nullable=False, index=True
    )

    literature: Mapped["Literature"] = relationship(back_populates="tag_links")
    tag: Mapped["Tag"] = relationship()


class LiteratureNote(Base):
    """Structured Markdown notes per literature item with optimistic locking."""

    __tablename__ = "literature_notes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    literature_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("literature.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note_type: Mapped[str] = mapped_column(String(32), nullable=False, default="general")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    literature: Mapped["Literature"] = relationship(back_populates="notes")


class PdfAnnotation(Base):
    """Structured non-destructive PDF highlights/annotations (never modifies PDF bytes)."""

    __tablename__ = "pdf_annotations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    literature_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("literature.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_asset_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("file_assets.id", ondelete="SET NULL"), nullable=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    rects_json: Mapped[list[dict[str, float]]] = mapped_column(JSON, nullable=False, default=list)
    quoted_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    color: Mapped[str] = mapped_column(String(32), nullable=False, default="yellow")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    literature: Mapped["Literature"] = relationship(back_populates="annotations")


class AsyncTask(Base):
    """Background task queue state persisted in SQLite for frontend polling."""

    __tablename__ = "async_tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    """Tamper-evident sanitized audit log recording actor, IP, action, target, status."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_ts_action", "timestamp", "action"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    actor: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False, default="anonymous")
    client_ip: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    action: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
