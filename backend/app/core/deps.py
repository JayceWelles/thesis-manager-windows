"""FastAPI dependencies for authentication, dual-identity scopes, CSRF, and optimistic locking."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, Request
from sqlalchemy import select

from app.core.audit import AuditService
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import AppError, ConflictError
from app.core.input_safety import safe_hostname, safe_urlparse
from app.core.security import constant_time_equals, hash_token
from app.models.entities import ApiToken, User, UserSession

LOOPBACK_ADDRS = frozenset({"127.0.0.1", "::1", "localhost"})
PROXY_FORWARD_HEADERS = (
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
    "forwarded",
    "tailscale-user-login",
    "x-tailscale-user",
)
STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
ETAG_VERSION_RE = re.compile(r'^(?:W/)?"?v?([0-9]{1,18})"?$')


@dataclass(frozen=True)
class ActorContext:
    user_id: str
    username: str
    actor: str
    actor_type: str  # "human" | "service"
    scopes: frozenset[str]
    auth_method: str  # "cookie" | "api_token"
    client_ip: str
    session_id: str | None = None
    token_id: str | None = None


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_db_manager(request: Request) -> DatabaseManager:
    return request.app.state.db


def get_audit_service(request: Request) -> AuditService:
    return request.app.state.audit


def get_peer_ip(request: Request) -> str:
    """Return the actual TCP socket peer IP (unspoofable by HTTP headers)."""
    peer = request.client.host if request.client else "unknown"
    return peer[:64]


def _is_loopback_peer(peer: str, settings: Settings | None) -> bool:
    if peer in LOOPBACK_ADDRS:
        return True
    return settings is not None and settings.env == "test" and peer == "testclient"


def _parse_valid_ip(raw: str) -> str | None:
    candidate = raw.strip()
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    if not candidate:
        return None
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def get_client_ip(request: Request, settings: Settings | None = None) -> str:
    """Resolve client IP safely.

    Never trusts X-Forwarded-For unless trusted local proxy mode (`trust_proxy_headers`) is
    explicitly enabled AND the socket peer is loopback. Even then, reads only the rightmost
    hop appended by the local reverse proxy (e.g. `tailscale serve`) and validates IP syntax.
    """
    cfg = settings or getattr(request.app.state, "settings", None)
    peer = get_peer_ip(request)
    if cfg is not None and cfg.trust_proxy_headers and _is_loopback_peer(peer, cfg):
        xff_values = request.headers.getlist("x-forwarded-for")
        if xff_values:
            hops = [
                h.strip()
                for raw_hdr in xff_values
                for h in raw_hdr.split(",")
                if h.strip()
            ]
            if hops:
                rightmost_ip = _parse_valid_ip(hops[-1])
                if rightmost_ip is not None:
                    return rightmost_ip[:64]
    return peer


def is_direct_loopback_request(request: Request, settings: Settings | None = None) -> bool:
    """True ONLY when TCP peer is loopback AND no reverse-proxy forwarding headers exist."""
    cfg = settings or getattr(request.app.state, "settings", None)
    peer = get_peer_ip(request)
    if not _is_loopback_peer(peer, cfg):
        return False
    for header in PROXY_FORWARD_HEADERS:
        if request.headers.get(header):
            return False
    return True


def is_https_request(request: Request, settings: Settings) -> bool:
    if settings.cookie_secure:
        return True
    if request.url.scheme == "https":
        return True
    if settings.trust_proxy_headers:
        proto = request.headers.get("x-forwarded-proto", "").lower()
        return proto == "https"
    return False


def validate_request_origin(
    request: Request,
    settings: Settings,
    *,
    require_present: bool = False,
    loopback_only: bool = False,
) -> None:
    """Strictly validate Origin/Referer/Sec-Fetch-Site against configured allowed_origins_list.

    NEVER blindly trusts the incoming Host header.
    """
    allowed = set(settings.allowed_origins_list)
    sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise AppError(403, "CSRF_ORIGIN_MISMATCH", "拒绝跨站请求（Sec-Fetch-Site: cross-site）")

    origin = request.headers.get("origin", "").strip().rstrip("/")
    referer = request.headers.get("referer", "").strip()

    if origin:
        if origin not in allowed:
            raise AppError(403, "CSRF_ORIGIN_MISMATCH", "请求来源（Origin）不在允许白名单内")
        if loopback_only:
            parsed_origin = safe_urlparse(origin)
            origin_host = (safe_hostname(parsed_origin) if parsed_origin is not None else None) or ""
            if origin_host not in LOOPBACK_ADDRS:
                raise AppError(
                    403,
                    "SETUP_LOOPBACK_ONLY",
                    "安全策略：首次初始化向导仅允许本机 127.0.0.1 / localhost 来源访问",
                )

    if referer:
        # Reaudit4 M-01: malformed Referer (e.g. "http://[::1/evil", "http://exam]ple.com/x")
        # makes urlparse raise ValueError; treat it as a forbidden origin instead of a 500.
        parsed = safe_urlparse(referer)
        if parsed is None:
            raise AppError(403, "CSRF_REFERER_MISMATCH", "请求来源（Referer）格式非法或不在允许白名单内")
        ref_origin = (
            f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
            if parsed.scheme and parsed.netloc
            else ""
        )
        if not ref_origin or ref_origin not in allowed:
            raise AppError(403, "CSRF_REFERER_MISMATCH", "请求来源（Referer）不在允许白名单内")
        if loopback_only:
            ref_host = safe_hostname(parsed) or ""
            if ref_host not in LOOPBACK_ADDRS:
                raise AppError(
                    403,
                    "SETUP_LOOPBACK_ONLY",
                    "安全策略：首次初始化向导仅允许本机 127.0.0.1 / localhost 来源访问",
                )

    if require_present and not origin and not referer:
        raise AppError(
            403,
            "CSRF_ORIGIN_MISSING",
            "Cookie 写操作必须携带合法白名单内的 Origin 或 Referer 请求头",
        )


def _validate_origin_and_csrf(
    request: Request,
    settings: Settings,
    session_csrf_token: str,
) -> None:
    if request.method not in STATE_CHANGING_METHODS:
        return

    # 1. Reject any present untrusted Origin / Referer / Sec-Fetch-Site immediately
    validate_request_origin(request, settings, require_present=False)

    # 2. Enforce Double-Submit + Synchronizer CSRF Token
    header_csrf = request.headers.get("x-csrf-token", "").strip()
    cookie_csrf = request.cookies.get(settings.csrf_cookie_name, "").strip()
    if (
        not header_csrf
        or not cookie_csrf
        or not constant_time_equals(header_csrf, cookie_csrf)
        or not constant_time_equals(header_csrf, session_csrf_token)
    ):
        raise AppError(403, "CSRF_TOKEN_INVALID", "缺少或无效的 CSRF 令牌（X-CSRF-Token）")

    # 3. Require Origin or Referer to be present on Cookie-authenticated state-changing requests
    validate_request_origin(request, settings, require_present=True)


def require_auth(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> ActorContext:
    """Authenticate either via Scoped API Token (Bearer) or HttpOnly Session Cookie (+ CSRF)."""
    client_ip = get_client_ip(request, settings)
    now = datetime.now(timezone.utc)

    # 1. Scoped API Token authentication (e.g., agent)
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise AppError(401, "INVALID_AUTH_HEADER", "无效的 Authorization 认证头")
        raw_token = parts[1].strip()
        t_hash = hash_token(raw_token)
        with dbm.write_session() as db:
            stmt = select(ApiToken).where(ApiToken.token_hash == t_hash)
            token_row = db.execute(stmt).scalar_one_or_none()
            if token_row is None or token_row.revoked_at is not None:
                raise AppError(401, "INVALID_API_TOKEN", "API Token 无效或已吊销")
            expires_at = _as_utc(token_row.expires_at)
            if expires_at is not None and expires_at <= now:
                raise AppError(401, "API_TOKEN_EXPIRED", "API Token 已过期")
            user = db.get(User, token_row.user_id)
            if user is None or not user.is_active:
                raise AppError(401, "USER_INACTIVE", "关联账号不可用")
            token_row.last_used_at = now
            actor_label = f"{token_row.actor_label}:{token_row.name}"
            scopes = frozenset(str(s) for s in (token_row.scopes or []))
            return ActorContext(
                user_id=user.id,
                username=user.username,
                actor=actor_label,
                actor_type="service",
                scopes=scopes,
                auth_method="api_token",
                client_ip=client_ip,
                token_id=token_row.id,
            )

    # 2. Cookie session authentication (interactive Web UI)
    raw_session = request.cookies.get(settings.session_cookie_name, "").strip()
    if not raw_session:
        raise AppError(401, "AUTH_REQUIRED", "未认证：请先登录")

    s_hash = hash_token(raw_session)
    with dbm.write_session() as db:
        stmt = select(UserSession).where(UserSession.token_hash == s_hash)
        sess = db.execute(stmt).scalar_one_or_none()
        if sess is None or sess.revoked_at is not None:
            raise AppError(401, "SESSION_INVALID", "会话无效或已登出，请重新登录")
        expires_at = _as_utc(sess.expires_at)
        if expires_at is None or expires_at <= now:
            raise AppError(401, "SESSION_EXPIRED", "会话已过期，请重新登录")
        user = db.get(User, sess.user_id)
        if user is None or not user.is_active:
            raise AppError(401, "USER_INACTIVE", "账号不可用")

        _validate_origin_and_csrf(request, settings, sess.csrf_token)

        sess.last_seen_at = now
        return ActorContext(
            user_id=user.id,
            username=user.username,
            actor=user.username,
            actor_type="human",
            scopes=frozenset({"read", "write", "admin"}),
            auth_method="cookie",
            client_ip=client_ip,
            session_id=sess.id,
        )


def require_scope(scope: str):
    """Dependency factory enforcing required scope on the authenticated actor."""

    def _checker(actor: ActorContext = Depends(require_auth)) -> ActorContext:
        if "admin" in actor.scopes or scope in actor.scopes:
            return actor
        raise AppError(403, "INSUFFICIENT_SCOPE", f"当前凭证缺少所需权限：{scope}")

    return _checker


def require_owner_session(actor: ActorContext = Depends(require_auth)) -> ActorContext:
    """Restrict sensitive account/token management to the primary human owner."""
    if actor.actor_type != "human":
        raise AppError(403, "OWNER_REQUIRED", "该操作仅限主账号本人执行")
    return actor


def parse_etag_version(if_match: str | None) -> int | None:
    if not if_match:
        return None
    val = if_match.strip()
    m = ETAG_VERSION_RE.match(val)
    if not m:
        raise AppError(400, "INVALID_IF_MATCH", f"无效的 If-Match ETag 格式：{if_match[:64]}")
    try:
        return int(m.group(1))
    except ValueError as exc:
        raise AppError(400, "INVALID_IF_MATCH", "无效的 If-Match ETag 版本号") from exc


def verify_optimistic_lock(
    *,
    body_version: int | None,
    if_match: str | None,
    current_version: int,
    resource_type: str,
    resource_id: str,
    current_state: dict[str, Any] | None = None,
) -> None:
    """Enforce optimistic locking via body.version or If-Match header; raise 409 on conflict."""
    header_version = parse_etag_version(if_match)
    if body_version is not None and header_version is not None and body_version != header_version:
        raise ConflictError(
            "VERSION_CONFLICT",
            "请求体 version 与 If-Match 请求头版本不一致",
            details={
                "resource_type": resource_type,
                "resource_id": resource_id,
                "body_version": body_version,
                "header_version": header_version,
                "current_version": current_version,
            },
        )
    expected = body_version if body_version is not None else header_version
    if expected is None:
        raise AppError(
            428,
            "VERSION_REQUIRED",
            "写操作必须提供 version 字段或 If-Match 请求头以防止并发覆盖",
            details={"current_version": current_version},
        )
    if expected != current_version:
        raise ConflictError(
            "VERSION_CONFLICT",
            f"{resource_type} 已被其他终端更新（预期版本 v{expected}，当前版本 v{current_version}），请刷新后合并",
            details={
                "resource_type": resource_type,
                "resource_id": resource_id,
                "expected_version": expected,
                "current_version": current_version,
                "current_state": current_state or {},
            },
        )


def format_etag(version: int) -> str:
    return f'"v{version}"'
