"""Application configuration with strict security defaults."""

from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.input_safety import safe_hostname, safe_urlparse

REPO_ROOT = Path(__file__).resolve().parents[3]
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class Settings(BaseSettings):
    """Runtime settings loaded from environment / .env with safe defaults."""

    model_config = SettingsConfigDict(
        env_prefix="THESIS_",
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Thesis Manager"
    app_version: str = "0.1.0"
    env: Literal["development", "production", "test"] = "development"

    # Network: strictly loopback only; 0.0.0.0 is forbidden by design (BRIEF v2)
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8765, ge=1024, le=65535)

    # Storage & Secrets
    data_dir: Path = Field(default_factory=lambda: REPO_ROOT / "data")
    secret_key: str = Field(default="")
    frontend_dist_dir: Path = Field(default_factory=lambda: REPO_ROOT / "frontend" / "dist")

    # Cookie / CORS / CSRF / Reverse Proxy Trust
    allowed_origins: str = Field(
        default="http://127.0.0.1:8765,http://localhost:8765,http://127.0.0.1:5173,http://localhost:5173"
    )
    trust_proxy_headers: bool = Field(default=False)
    cookie_secure: bool = Field(default=False)
    session_cookie_name: str = Field(default="thesis_session")
    csrf_cookie_name: str = Field(default="thesis_csrf")
    session_ttl_hours: int = Field(default=168, ge=1, le=24 * 30)

    # Offline & Privacy
    strict_offline_mode: bool = Field(default=False)

    # Upload & Document Parsing Safety Limits
    max_document_bytes: int = Field(default=200 * 1024 * 1024, ge=1024)
    max_video_bytes: int = Field(default=2 * 1024 * 1024 * 1024, ge=1024)
    max_docx_uncompressed_bytes: int = Field(default=100 * 1024 * 1024, ge=1024)
    max_docx_compression_ratio: float = Field(default=100.0, ge=2.0)
    max_docx_zip_entries: int = Field(default=2000, ge=10)

    # Web Snapshot Safety Limits
    web_snapshot_timeout_seconds: float = Field(default=15.0, ge=1.0, le=60.0)
    web_snapshot_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    web_snapshot_max_image_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    web_snapshot_max_images: int = Field(default=20, ge=0, le=100)
    web_snapshot_max_redirects: int = Field(default=5, ge=0, le=10)

    # Async Worker Pool
    task_workers: int = Field(default=4, ge=1, le=16)

    @field_validator("host")
    @classmethod
    def validate_loopback_host(cls, v: str) -> str:
        normalized = v.strip().lower()
        if normalized not in ALLOWED_LOOPBACK_HOSTS:
            raise ValueError(
                f"安全策略禁止绑定非回环地址 '{v}'（严禁绑定 0.0.0.0 或公网/局域网网卡）。"
                "请将 THESIS_HOST 设为 127.0.0.1；远程访问请使用宿主机 tailscale serve。"
            )
        return normalized

    @property
    def resolved_data_dir(self) -> Path:
        p = self.data_dir
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        else:
            p = p.resolve()
        return p

    @property
    def db_path(self) -> Path:
        return self.resolved_data_dir / "thesis_manager.db"

    @property
    def blobs_dir(self) -> Path:
        return self.resolved_data_dir / "blobs"

    @property
    def config_dir(self) -> Path:
        return self.resolved_data_dir / "config"

    @property
    def logs_dir(self) -> Path:
        return self.resolved_data_dir / "logs"

    @property
    def tmp_dir(self) -> Path:
        return self.resolved_data_dir / "tmp"

    @property
    def allowed_origins_list(self) -> list[str]:
        origins = [o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()]
        # Always allow own loopback origin
        for own in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            if own not in origins:
                origins.append(own)
        return origins

    @property
    def trusted_hosts_list(self) -> list[str]:
        hosts: list[str] = ["127.0.0.1", "localhost", "::1", "[::1]"]
        for origin in self.allowed_origins_list:
            parsed_origin = safe_urlparse(origin)
            if parsed_origin is None:
                # Malformed configured origin (e.g. unbalanced IPv6 bracket): ignore it safely.
                continue
            hostname = safe_hostname(parsed_origin) or ""
            if hostname and hostname not in hosts:
                hosts.append(hostname)
                if ":" in hostname and f"[{hostname}]" not in hosts:
                    hosts.append(f"[{hostname}]")
        if self.env == "test" and "testserver" not in hosts:
            hosts.append("testserver")
        return hosts

    def ensure_directories(self) -> None:
        """Create required local data directories with restrictive permissions."""
        for directory in (
            self.resolved_data_dir,
            self.blobs_dir,
            self.config_dir,
            self.logs_dir,
            self.tmp_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                try:
                    os.chmod(directory, 0o700)
                except OSError:
                    pass

    def get_or_create_secret_key(self) -> str:
        """Load secret key from env or local protected file; auto-generate if absent."""
        if self.secret_key and len(self.secret_key) >= 32:
            return self.secret_key

        self.ensure_directories()
        key_file = self.config_dir / "secret.key"
        if key_file.exists():
            if key_file.is_symlink() or getattr(key_file, "is_junction", lambda: False)():
                raise RuntimeError("Refusing to read secret.key through a symbolic link or junction.")
            stored = key_file.read_text(encoding="utf-8").strip()
            if len(stored) >= 32:
                self.secret_key = stored
                return stored

        generated = secrets.token_urlsafe(48)
        tmp_key_file = self.config_dir / f".secret.key.{secrets.token_hex(8)}"
        fd = os.open(
            str(tmp_key_file),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600 if os.name == "posix" else 0o666,
        )
        try:
            os.write(fd, (generated + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp_key_file, key_file)
        if os.name == "posix":
            try:
                os.chmod(key_file, 0o600)
            except OSError:
                pass
        self.secret_key = generated
        return generated


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    settings.get_or_create_secret_key()
    return settings
