"""SQLite (WAL mode) database engine, single-writer lock, and FTS5 bootstrap."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.input_safety import db_json_deserializer, db_json_serializer

BACKEND_DIR = Path(__file__).resolve().parents[2]

FTS5_SCHEMA_STATEMENTS = (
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


def _configure_sqlite_connection(dbapi_conn: Any, _connection_record: Any) -> None:
    if not isinstance(dbapi_conn, sqlite3.Connection):
        return
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=10000;")
        cursor.execute("PRAGMA temp_store=MEMORY;")
    finally:
        cursor.close()


class DatabaseManager:
    """Manages SQLite WAL engine, sessions, and serialized single-writer locking."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.settings.ensure_directories()
        self.db_path = self.settings.db_path
        self.write_lock = threading.RLock()
        self.engine: Engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False, "timeout": 30},
            future=True,
            pool_pre_ping=True,
            # Reaudit4 M-03: JSON columns never commit / never return lone UTF-16 surrogates,
            # so a single poisoned value can no longer break list/detail serialization.
            json_serializer=db_json_serializer,
            json_deserializer=db_json_deserializer,
        )
        event.listen(self.engine, "connect", _configure_sqlite_connection)
        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )

    def init_schema(self) -> None:
        """Apply Alembic migrations (including FTS5 shadow virtual tables) idempotently."""
        alembic_ini = BACKEND_DIR / "alembic.ini"
        alembic_dir = BACKEND_DIR / "alembic"
        alembic_cfg = AlembicConfig(str(alembic_ini))
        alembic_cfg.set_main_option("script_location", str(alembic_dir))
        alembic_cfg.attributes["skip_logging_config"] = True

        with self.write_lock:
            with self.engine.begin() as conn:
                alembic_cfg.attributes["connection"] = conn
                command.upgrade(alembic_cfg, "head")
                for stmt in FTS5_SCHEMA_STATEMENTS:
                    conn.execute(text(stmt))

    @contextmanager
    def read_session(self) -> Iterator[Session]:
        db = self.SessionLocal()
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def write_session(self) -> Iterator[Session]:
        """Serialize SQLite writers to prevent SQLITE_BUSY under concurrent access."""
        with self.write_lock:
            db = self.SessionLocal()
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

    def check_integrity(self) -> dict[str, Any]:
        with self.engine.connect() as conn:
            journal_mode = str(conn.execute(text("PRAGMA journal_mode;")).scalar() or "").lower()
            busy_timeout = int(conn.execute(text("PRAGMA busy_timeout;")).scalar() or 0)
            foreign_keys = bool(conn.execute(text("PRAGMA foreign_keys;")).scalar() or 0)
            quick_check = str(conn.execute(text("PRAGMA quick_check;")).scalar() or "")
            sqlite_version = str(conn.execute(text("SELECT sqlite_version();")).scalar() or "")
        return {
            "ok": quick_check.lower() == "ok" and journal_mode == "wal",
            "sqlite_version": sqlite_version,
            "journal_mode": journal_mode,
            "busy_timeout_ms": busy_timeout,
            "foreign_keys": foreign_keys,
            "integrity": quick_check,
        }

    def dispose(self) -> None:
        self.engine.dispose()
