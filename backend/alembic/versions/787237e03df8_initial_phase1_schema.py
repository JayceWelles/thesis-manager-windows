"""initial_phase1_schema

Revision ID: 787237e03df8
Revises:
Create Date: 2026-11-24 19:01:32.115184
"""

from __future__ import annotations

from alembic import context, op
import sqlalchemy as sa


revision = "787237e03df8"
down_revision = None
branch_labels = None
depends_on = None

FTS5_UPGRADE_STATEMENTS = (
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS literature_fts_jieba USING fts5(
        literature_id UNINDEXED,
        title_seg,
        authors_seg,
        abstract_seg,
        keywords_seg,
        full_text_seg,
        notes_seg,
        tokenize='unicode61 remove_diacritics 0'
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS literature_fts_trigram USING fts5(
        literature_id UNINDEXED,
        title_raw,
        authors_raw,
        abstract_raw,
        full_text_raw,
        notes_raw,
        tokenize='trigram'
    )
    """,
)


def _existing_tables() -> set[str]:
    if context.is_offline_mode():
        return set()
    bind = op.get_bind()
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    existing = _existing_tables()

    if "async_tasks" not in existing:
        op.create_table(
            "async_tasks",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("task_type", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("progress", sa.Integer(), nullable=False),
            sa.Column("message", sa.String(length=500), nullable=False),
            sa.Column("payload_json", sa.JSON(), nullable=False),
            sa.Column("result_json", sa.JSON(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("async_tasks", schema=None) as batch_op:
            batch_op.create_index(batch_op.f("ix_async_tasks_status"), ["status"], unique=False)
            batch_op.create_index(
                batch_op.f("ix_async_tasks_task_type"), ["task_type"], unique=False
            )

    if "audit_logs" not in existing:
        op.create_table(
            "audit_logs",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(length=128), nullable=False),
            sa.Column("actor_type", sa.String(length=32), nullable=False),
            sa.Column("client_ip", sa.String(length=64), nullable=False),
            sa.Column("action", sa.String(length=128), nullable=False),
            sa.Column("resource_type", sa.String(length=64), nullable=False),
            sa.Column("resource_id", sa.String(length=128), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("detail_json", sa.JSON(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("audit_logs", schema=None) as batch_op:
            batch_op.create_index(batch_op.f("ix_audit_logs_action"), ["action"], unique=False)
            batch_op.create_index(batch_op.f("ix_audit_logs_actor"), ["actor"], unique=False)
            batch_op.create_index(
                batch_op.f("ix_audit_logs_timestamp"), ["timestamp"], unique=False
            )
            batch_op.create_index("ix_audit_logs_ts_action", ["timestamp", "action"], unique=False)

    if "collections" not in existing:
        op.create_table(
            "collections",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("parent_id", sa.String(length=36), nullable=True),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("sort_order", sa.Integer(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["parent_id"], ["collections.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("collections", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_collections_parent_id"), ["parent_id"], unique=False
            )

    if "file_assets" not in existing:
        op.create_table(
            "file_assets",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("uuid_filename", sa.String(length=64), nullable=False),
            sa.Column("storage_rel_path", sa.String(length=255), nullable=False),
            sa.Column("original_filename", sa.String(length=512), nullable=False),
            sa.Column("mime_type", sa.String(length=128), nullable=False),
            sa.Column("detected_kind", sa.String(length=32), nullable=False),
            sa.Column("size_bytes", sa.Integer(), nullable=False),
            sa.Column("sha256", sa.String(length=64), nullable=False),
            sa.Column("width", sa.Integer(), nullable=True),
            sa.Column("height", sa.Integer(), nullable=True),
            sa.Column("dpi", sa.Integer(), nullable=True),
            sa.Column("exif_stripped", sa.Boolean(), nullable=False),
            sa.Column("page_count", sa.Integer(), nullable=True),
            sa.Column("created_by", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("storage_rel_path"),
            sa.UniqueConstraint("uuid_filename"),
        )
        with op.batch_alter_table("file_assets", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_file_assets_detected_kind"), ["detected_kind"], unique=False
            )
            batch_op.create_index(batch_op.f("ix_file_assets_sha256"), ["sha256"], unique=False)

    if "login_rate_limits" not in existing:
        op.create_table(
            "login_rate_limits",
            sa.Column("key", sa.String(length=160), nullable=False),
            sa.Column("failure_count", sa.Integer(), nullable=False),
            sa.Column("first_failure_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("key"),
        )

    if "system_settings" not in existing:
        op.create_table(
            "system_settings",
            sa.Column("key", sa.String(length=128), nullable=False),
            sa.Column("value_json", sa.JSON(), nullable=False),
            sa.Column("updated_by", sa.String(length=64), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("key"),
        )

    if "tags" not in existing:
        op.create_table(
            "tags",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("color", sa.String(length=32), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("tags", schema=None) as batch_op:
            batch_op.create_index(batch_op.f("ix_tags_name"), ["name"], unique=True)

    if "users" not in existing:
        op.create_table(
            "users",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("username", sa.String(length=64), nullable=False),
            sa.Column("display_name", sa.String(length=128), nullable=False),
            sa.Column("password_hash", sa.String(length=512), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("users", schema=None) as batch_op:
            batch_op.create_index(batch_op.f("ix_users_username"), ["username"], unique=True)

    if "api_tokens" not in existing:
        op.create_table(
            "api_tokens",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.String(length=36), nullable=False),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("actor_label", sa.String(length=64), nullable=False),
            sa.Column("token_prefix", sa.String(length=32), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("scopes", sa.JSON(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("api_tokens", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_api_tokens_token_hash"), ["token_hash"], unique=True
            )
            batch_op.create_index(batch_op.f("ix_api_tokens_user_id"), ["user_id"], unique=False)

    if "literature" not in existing:
        op.create_table(
            "literature",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("item_type", sa.String(length=32), nullable=False),
            sa.Column("title", sa.String(length=1000), nullable=False),
            sa.Column("title_norm", sa.String(length=1000), nullable=False),
            sa.Column("authors", sa.JSON(), nullable=False),
            sa.Column("first_author_norm", sa.String(length=256), nullable=False),
            sa.Column("year", sa.Integer(), nullable=True),
            sa.Column("journal_or_venue", sa.String(length=500), nullable=False),
            sa.Column("volume", sa.String(length=64), nullable=False),
            sa.Column("issue", sa.String(length=64), nullable=False),
            sa.Column("pages", sa.String(length=64), nullable=False),
            sa.Column("publisher", sa.String(length=300), nullable=False),
            sa.Column("doi", sa.String(length=256), nullable=False),
            sa.Column("isbn", sa.String(length=64), nullable=False),
            sa.Column("url", sa.String(length=2048), nullable=False),
            sa.Column("accessed_date", sa.String(length=32), nullable=False),
            sa.Column("abstract", sa.Text(), nullable=False),
            sa.Column("keywords", sa.JSON(), nullable=False),
            sa.Column("language", sa.String(length=16), nullable=False),
            sa.Column("full_text", sa.Text(), nullable=False),
            sa.Column("custom_metadata", sa.JSON(), nullable=False),
            sa.Column("csl_json", sa.JSON(), nullable=False),
            sa.Column("reading_status", sa.String(length=32), nullable=False),
            sa.Column("importance", sa.Integer(), nullable=False),
            sa.Column("primary_file_id", sa.String(length=36), nullable=True),
            sa.Column("snapshot_html_file_id", sa.String(length=36), nullable=True),
            sa.Column("snapshot_md", sa.Text(), nullable=False),
            sa.Column("snapshot_fetched_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("created_by", sa.String(length=64), nullable=False),
            sa.Column("updated_by", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["primary_file_id"], ["file_assets.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(
                ["snapshot_html_file_id"], ["file_assets.id"], ondelete="SET NULL"
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("literature", schema=None) as batch_op:
            batch_op.create_index(batch_op.f("ix_literature_doi"), ["doi"], unique=False)
            batch_op.create_index(
                batch_op.f("ix_literature_first_author_norm"),
                ["first_author_norm"],
                unique=False,
            )
            batch_op.create_index(
                batch_op.f("ix_literature_item_type"), ["item_type"], unique=False
            )
            batch_op.create_index(
                batch_op.f("ix_literature_reading_status"), ["reading_status"], unique=False
            )
            batch_op.create_index(
                batch_op.f("ix_literature_title_norm"), ["title_norm"], unique=False
            )
            batch_op.create_index(batch_op.f("ix_literature_year"), ["year"], unique=False)

    if "user_sessions" not in existing:
        op.create_table(
            "user_sessions",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.String(length=36), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("csrf_token", sa.String(length=128), nullable=False),
            sa.Column("client_ip", sa.String(length=64), nullable=False),
            sa.Column("user_agent", sa.String(length=512), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("user_sessions", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_user_sessions_token_hash"), ["token_hash"], unique=True
            )
            batch_op.create_index(
                batch_op.f("ix_user_sessions_user_id"), ["user_id"], unique=False
            )

    if "literature_collections" not in existing:
        op.create_table(
            "literature_collections",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("literature_id", sa.String(length=36), nullable=False),
            sa.Column("collection_id", sa.String(length=36), nullable=False),
            sa.ForeignKeyConstraint(["collection_id"], ["collections.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["literature_id"], ["literature.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("literature_id", "collection_id", name="uq_lit_collection"),
        )
        with op.batch_alter_table("literature_collections", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_literature_collections_collection_id"),
                ["collection_id"],
                unique=False,
            )
            batch_op.create_index(
                batch_op.f("ix_literature_collections_literature_id"),
                ["literature_id"],
                unique=False,
            )

    if "literature_files" not in existing:
        op.create_table(
            "literature_files",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("literature_id", sa.String(length=36), nullable=False),
            sa.Column("file_asset_id", sa.String(length=36), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["file_asset_id"], ["file_assets.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["literature_id"], ["literature.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("literature_id", "file_asset_id", name="uq_lit_file_asset"),
        )
        with op.batch_alter_table("literature_files", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_literature_files_file_asset_id"),
                ["file_asset_id"],
                unique=False,
            )
            batch_op.create_index(
                batch_op.f("ix_literature_files_literature_id"),
                ["literature_id"],
                unique=False,
            )

    if "literature_notes" not in existing:
        op.create_table(
            "literature_notes",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("literature_id", sa.String(length=36), nullable=False),
            sa.Column("title", sa.String(length=300), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("note_type", sa.String(length=32), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("created_by", sa.String(length=64), nullable=False),
            sa.Column("updated_by", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["literature_id"], ["literature.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("literature_notes", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_literature_notes_literature_id"),
                ["literature_id"],
                unique=False,
            )

    if "literature_tags" not in existing:
        op.create_table(
            "literature_tags",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("literature_id", sa.String(length=36), nullable=False),
            sa.Column("tag_id", sa.String(length=36), nullable=False),
            sa.ForeignKeyConstraint(["literature_id"], ["literature.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["tag_id"], ["tags.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("literature_id", "tag_id", name="uq_lit_tag"),
        )
        with op.batch_alter_table("literature_tags", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_literature_tags_literature_id"),
                ["literature_id"],
                unique=False,
            )
            batch_op.create_index(
                batch_op.f("ix_literature_tags_tag_id"), ["tag_id"], unique=False
            )

    if "pdf_annotations" not in existing:
        op.create_table(
            "pdf_annotations",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("literature_id", sa.String(length=36), nullable=False),
            sa.Column("file_asset_id", sa.String(length=36), nullable=True),
            sa.Column("page_number", sa.Integer(), nullable=False),
            sa.Column("rects_json", sa.JSON(), nullable=False),
            sa.Column("quoted_text", sa.Text(), nullable=False),
            sa.Column("comment", sa.Text(), nullable=False),
            sa.Column("color", sa.String(length=32), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("created_by", sa.String(length=64), nullable=False),
            sa.Column("updated_by", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["file_asset_id"], ["file_assets.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["literature_id"], ["literature.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        with op.batch_alter_table("pdf_annotations", schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f("ix_pdf_annotations_literature_id"),
                ["literature_id"],
                unique=False,
            )

    # Create SQLite FTS5 shadow virtual tables for Chinese jieba & trigram search
    for stmt in FTS5_UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS literature_fts_trigram")
    op.execute("DROP TABLE IF EXISTS literature_fts_jieba")

    with op.batch_alter_table("pdf_annotations", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_pdf_annotations_literature_id"))

    op.drop_table("pdf_annotations")
    with op.batch_alter_table("literature_tags", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_literature_tags_tag_id"))
        batch_op.drop_index(batch_op.f("ix_literature_tags_literature_id"))

    op.drop_table("literature_tags")
    with op.batch_alter_table("literature_notes", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_literature_notes_literature_id"))

    op.drop_table("literature_notes")
    with op.batch_alter_table("literature_files", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_literature_files_literature_id"))
        batch_op.drop_index(batch_op.f("ix_literature_files_file_asset_id"))

    op.drop_table("literature_files")
    with op.batch_alter_table("literature_collections", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_literature_collections_literature_id"))
        batch_op.drop_index(batch_op.f("ix_literature_collections_collection_id"))

    op.drop_table("literature_collections")
    with op.batch_alter_table("user_sessions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_user_sessions_user_id"))
        batch_op.drop_index(batch_op.f("ix_user_sessions_token_hash"))

    op.drop_table("user_sessions")
    with op.batch_alter_table("literature", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_literature_year"))
        batch_op.drop_index(batch_op.f("ix_literature_title_norm"))
        batch_op.drop_index(batch_op.f("ix_literature_reading_status"))
        batch_op.drop_index(batch_op.f("ix_literature_item_type"))
        batch_op.drop_index(batch_op.f("ix_literature_first_author_norm"))
        batch_op.drop_index(batch_op.f("ix_literature_doi"))

    op.drop_table("literature")
    with op.batch_alter_table("api_tokens", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_api_tokens_user_id"))
        batch_op.drop_index(batch_op.f("ix_api_tokens_token_hash"))

    op.drop_table("api_tokens")
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_users_username"))

    op.drop_table("users")
    with op.batch_alter_table("tags", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_tags_name"))

    op.drop_table("tags")
    op.drop_table("system_settings")
    op.drop_table("login_rate_limits")
    with op.batch_alter_table("file_assets", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_file_assets_sha256"))
        batch_op.drop_index(batch_op.f("ix_file_assets_detected_kind"))

    op.drop_table("file_assets")
    with op.batch_alter_table("collections", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_collections_parent_id"))

    op.drop_table("collections")
    with op.batch_alter_table("audit_logs", schema=None) as batch_op:
        batch_op.drop_index("ix_audit_logs_ts_action")
        batch_op.drop_index(batch_op.f("ix_audit_logs_timestamp"))
        batch_op.drop_index(batch_op.f("ix_audit_logs_actor"))
        batch_op.drop_index(batch_op.f("ix_audit_logs_action"))

    op.drop_table("audit_logs")
    with op.batch_alter_table("async_tasks", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_async_tasks_task_type"))
        batch_op.drop_index(batch_op.f("ix_async_tasks_status"))

    op.drop_table("async_tasks")
