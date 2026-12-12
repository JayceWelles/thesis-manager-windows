"""Authentication, localhost setup wizard, session management, and Scoped API Token endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select

from app.core.audit import AuditService
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.deps import (
    ActorContext,
    get_audit_service,
    get_client_ip,
    get_db_manager,
    get_peer_ip,
    get_settings_dep,
    is_direct_loopback_request,
    is_https_request,
    require_auth,
    require_owner_session,
    validate_request_origin,
)
from app.core.exceptions import AppError, NotFoundError
from app.core.rate_limit import (
    check_login_allowed,
    clear_login_failures,
    record_login_failure,
)
from app.core.security import (
    generate_api_token,
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_token,
    needs_rehash,
    validate_password_strength,
    verify_password,
)
from app.models.entities import ApiToken, User, UserSession
from app.schemas.auth import (
    ActorInfoResponse,
    ApiTokenCreatedResponse,
    ApiTokenResponse,
    ChangePasswordRequest,
    CreateApiTokenRequest,
    LoginRequest,
    SetupRequest,
    SetupStatusResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_auth_cookies(
    response: Response,
    *,
    request: Request,
    settings: Settings,
    raw_session_token: str,
    csrf_token: str,
) -> None:
    secure_flag = is_https_request(request, settings)
    max_age = settings.session_ttl_hours * 3600
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_session_token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=secure_flag,
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        samesite="lax",
        secure=secure_flag,
        path="/",
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(key=settings.session_cookie_name, path="/")
    response.delete_cookie(key=settings.csrf_cookie_name, path="/")


@router.get("/setup-status", response_model=SetupStatusResponse)
def get_setup_status(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> SetupStatusResponse:
    with dbm.read_session() as db:
        count = int(db.execute(select(func.count(User.id))).scalar() or 0)
    initialized = count > 0
    return SetupStatusResponse(
        initialized=initialized,
        setup_allowed=(not initialized) and is_direct_loopback_request(request, settings),
    )


@router.post("/setup", response_model=ActorInfoResponse, status_code=201)
def run_initial_setup(
    payload: SetupRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> ActorInfoResponse:
    client_ip = get_client_ip(request, settings)
    try:
        validate_request_origin(request, settings, require_present=False, loopback_only=True)
    except AppError as exc:
        with dbm.write_session() as db:
            audit.log(
                db,
                actor="anonymous",
                actor_type="anonymous",
                client_ip=client_ip,
                action="auth.setup",
                status="denied",
                detail={"reason": exc.code},
            )
        raise

    if not is_direct_loopback_request(request, settings):
        with dbm.write_session() as db:
            audit.log(
                db,
                actor="anonymous",
                actor_type="anonymous",
                client_ip=client_ip,
                action="auth.setup",
                status="denied",
                detail={"reason": "non_loopback_or_proxied"},
            )
        raise AppError(
            403,
            "SETUP_LOOPBACK_ONLY",
            "安全策略：首次初始化向导仅允许在本机 127.0.0.1 直连打开，禁止远程或代理初始化",
        )

    ok, reason = validate_password_strength(payload.password)
    if not ok:
        raise AppError(400, "WEAK_PASSWORD", reason)

    now = datetime.now(timezone.utc)
    raw_session = generate_session_token()
    csrf_token = generate_csrf_token()

    with dbm.write_session() as db:
        existing_count = int(db.execute(select(func.count(User.id))).scalar() or 0)
        if existing_count > 0:
            raise AppError(409, "ALREADY_INITIALIZED", "系统已完成初始化，禁止重复执行初始化向导")

        user = User(
            username=payload.username.strip(),
            display_name=payload.display_name.strip(),
            password_hash=hash_password(payload.password),
            role="owner",
            is_active=True,
            password_changed_at=now,
        )
        db.add(user)
        db.flush()

        session = UserSession(
            user_id=user.id,
            token_hash=hash_token(raw_session),
            csrf_token=csrf_token,
            client_ip=client_ip,
            user_agent=request.headers.get("user-agent", "")[:500],
            expires_at=now + timedelta(hours=settings.session_ttl_hours),
        )
        db.add(session)
        audit.log(
            db,
            actor=user.username,
            actor_type="human",
            client_ip=client_ip,
            action="auth.setup",
            resource_type="user",
            resource_id=user.id,
            status="success",
            detail={"username": user.username},
        )

    _set_auth_cookies(
        response,
        request=request,
        settings=settings,
        raw_session_token=raw_session,
        csrf_token=csrf_token,
    )
    return ActorInfoResponse(
        user_id=user.id,
        username=user.username,
        display_name=user.display_name,
        actor=user.username,
        actor_type="human",
        auth_method="cookie",
        scopes=["read", "write", "admin"],
        csrf_token=csrf_token,
    )


@router.post("/login", response_model=ActorInfoResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> ActorInfoResponse:
    client_ip = get_client_ip(request, settings)
    peer_ip = get_peer_ip(request)
    username = payload.username.strip()

    try:
        validate_request_origin(request, settings, require_present=False)
    except AppError as exc:
        with dbm.write_session() as db:
            audit.log(
                db,
                actor=username or "anonymous",
                actor_type="anonymous",
                client_ip=client_ip,
                action="auth.login",
                status="denied",
                detail={"reason": exc.code},
            )
        raise

    pending_error: AppError | None = None
    with dbm.write_session() as db:
        allowed, retry_after = check_login_allowed(db, client_ip, username, peer_ip=peer_ip)
        if not allowed:
            audit.log(
                db,
                actor=username or "anonymous",
                actor_type="anonymous",
                client_ip=client_ip,
                action="auth.login",
                status="rate_limited",
                detail={"retry_after_seconds": retry_after},
            )
            pending_error = AppError(
                429,
                "RATE_LIMITED",
                f"登录失败次数过多，请在 {retry_after} 秒后重试",
                details={"retry_after_seconds": retry_after},
                headers={"Retry-After": str(retry_after)},
            )
        else:
            user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
            valid = verify_password(
                user.password_hash if (user and user.is_active) else None, payload.password
            )
            if not valid or user is None:
                lock_sec = record_login_failure(db, client_ip, username, peer_ip=peer_ip)
                audit.log(
                    db,
                    actor=username or "anonymous",
                    actor_type="anonymous",
                    client_ip=client_ip,
                    action="auth.login",
                    status="failure",
                    detail={"backoff_seconds": lock_sec},
                )
                headers = {"Retry-After": str(lock_sec)} if lock_sec > 0 else {}
                pending_error = AppError(
                    401,
                    "INVALID_CREDENTIALS",
                    "用户名或密码错误",
                    headers=headers,
                )
            else:
                clear_login_failures(db, client_ip, username, peer_ip=peer_ip)
                if needs_rehash(user.password_hash):
                    user.password_hash = hash_password(payload.password)

                now = datetime.now(timezone.utc)
                raw_session = generate_session_token()
                csrf_token = generate_csrf_token()
                sess = UserSession(
                    user_id=user.id,
                    token_hash=hash_token(raw_session),
                    csrf_token=csrf_token,
                    client_ip=client_ip,
                    user_agent=request.headers.get("user-agent", "")[:500],
                    expires_at=now + timedelta(hours=settings.session_ttl_hours),
                )
                db.add(sess)
                db.flush()
                audit.log(
                    db,
                    actor=user.username,
                    actor_type="human",
                    client_ip=client_ip,
                    action="auth.login",
                    resource_type="session",
                    resource_id=sess.id,
                    status="success",
                )
                user_id = user.id
                uname = user.username
                dname = user.display_name

    if pending_error is not None:
        raise pending_error

    _set_auth_cookies(
        response,
        request=request,
        settings=settings,
        raw_session_token=raw_session,
        csrf_token=csrf_token,
    )
    return ActorInfoResponse(
        user_id=user_id,
        username=uname,
        display_name=dname,
        actor=uname,
        actor_type="human",
        auth_method="cookie",
        scopes=["read", "write", "admin"],
        csrf_token=csrf_token,
    )


@router.post("/logout")
def logout(
    response: Response,
    actor: ActorContext = Depends(require_auth),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    with dbm.write_session() as db:
        if actor.session_id:
            sess = db.get(UserSession, actor.session_id)
            if sess is not None and sess.revoked_at is None:
                sess.revoked_at = now
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="auth.logout",
            resource_type="session",
            resource_id=actor.session_id or "",
            status="success",
        )
    _clear_auth_cookies(response, settings)
    return {"status": "logged_out"}


@router.post("/logout-all")
def logout_all_sessions(
    response: Response,
    actor: ActorContext = Depends(require_owner_session),
    settings: Settings = Depends(get_settings_dep),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, int | str]:
    now = datetime.now(timezone.utc)
    revoked_count = 0
    with dbm.write_session() as db:
        sessions = (
            db.execute(
                select(UserSession).where(
                    UserSession.user_id == actor.user_id,
                    UserSession.revoked_at.is_(None),
                )
            )
            .scalars()
            .all()
        )
        for sess in sessions:
            sess.revoked_at = now
            revoked_count += 1
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="auth.logout_all",
            resource_type="user",
            resource_id=actor.user_id,
            status="success",
            detail={"revoked_sessions": revoked_count},
        )
    _clear_auth_cookies(response, settings)
    return {"status": "all_sessions_revoked", "revoked_count": revoked_count}


@router.get("/me", response_model=ActorInfoResponse)
def get_me(
    actor: ActorContext = Depends(require_auth),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> ActorInfoResponse:
    csrf_token = None
    with dbm.read_session() as db:
        user = db.get(User, actor.user_id)
        if user is None:
            raise AppError(401, "USER_NOT_FOUND", "账号不存在")
        if actor.session_id:
            sess = db.get(UserSession, actor.session_id)
            if sess:
                csrf_token = sess.csrf_token
        display_name = user.display_name

    return ActorInfoResponse(
        user_id=actor.user_id,
        username=actor.username,
        display_name=display_name,
        actor=actor.actor,
        actor_type=actor.actor_type,
        auth_method=actor.auth_method,
        scopes=sorted(actor.scopes),
        csrf_token=csrf_token,
    )


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    actor: ActorContext = Depends(require_owner_session),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, str]:
    ok, reason = validate_password_strength(payload.new_password)
    if not ok:
        raise AppError(400, "WEAK_PASSWORD", reason)

    now = datetime.now(timezone.utc)
    auth_failed = False
    with dbm.write_session() as db:
        user = db.get(User, actor.user_id)
        if user is None or not verify_password(user.password_hash, payload.current_password):
            audit.log(
                db,
                actor=actor.actor,
                actor_type=actor.actor_type,
                client_ip=actor.client_ip,
                action="auth.change_password",
                status="failure",
            )
            auth_failed = True
        else:
            user.password_hash = hash_password(payload.new_password)
            user.password_changed_at = now

            # Revoke all other sessions
            other_sessions = (
                db.execute(
                    select(UserSession).where(
                        UserSession.user_id == user.id,
                        UserSession.revoked_at.is_(None),
                    )
                )
                .scalars()
                .all()
            )
            for sess in other_sessions:
                if sess.id != actor.session_id:
                    sess.revoked_at = now

            audit.log(
                db,
                actor=actor.actor,
                actor_type=actor.actor_type,
                client_ip=actor.client_ip,
                action="auth.change_password",
                resource_type="user",
                resource_id=user.id,
                status="success",
            )
    if auth_failed:
        raise AppError(401, "INVALID_CREDENTIALS", "当前密码校验失败")
    return {"status": "password_updated"}


@router.get("/tokens", response_model=list[ApiTokenResponse])
def list_api_tokens(
    actor: ActorContext = Depends(require_owner_session),
    dbm: DatabaseManager = Depends(get_db_manager),
) -> list[ApiTokenResponse]:
    with dbm.read_session() as db:
        rows = (
            db.execute(
                select(ApiToken)
                .where(ApiToken.user_id == actor.user_id)
                .order_by(ApiToken.created_at.desc())
            )
            .scalars()
            .all()
        )
    return [
        ApiTokenResponse(
            id=r.id,
            name=r.name,
            actor_label=r.actor_label,
            token_prefix=r.token_prefix,
            scopes=list(r.scopes or []),
            expires_at=r.expires_at,
            last_used_at=r.last_used_at,
            revoked_at=r.revoked_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/tokens", response_model=ApiTokenCreatedResponse, status_code=201)
def create_api_token(
    payload: CreateApiTokenRequest,
    actor: ActorContext = Depends(require_owner_session),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> ApiTokenCreatedResponse:
    raw_token, prefix, t_hash = generate_api_token()
    now = datetime.now(timezone.utc)
    expires_at = (
        now + timedelta(days=payload.expires_in_days) if payload.expires_in_days is not None else None
    )

    with dbm.write_session() as db:
        row = ApiToken(
            user_id=actor.user_id,
            name=payload.name.strip(),
            actor_label=payload.actor_label.strip(),
            token_prefix=prefix,
            token_hash=t_hash,
            scopes=list(dict.fromkeys(payload.scopes)),
            expires_at=expires_at,
        )
        db.add(row)
        db.flush()
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="auth.token.create",
            resource_type="api_token",
            resource_id=row.id,
            status="success",
            detail={"name": row.name, "actor_label": row.actor_label, "scopes": row.scopes},
        )

    return ApiTokenCreatedResponse(
        id=row.id,
        name=row.name,
        actor_label=row.actor_label,
        token_prefix=row.token_prefix,
        scopes=list(row.scopes or []),
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        created_at=row.created_at,
        raw_token=raw_token,
    )


@router.delete("/tokens/{token_id}")
def revoke_api_token(
    token_id: str,
    actor: ActorContext = Depends(require_owner_session),
    dbm: DatabaseManager = Depends(get_db_manager),
    audit: AuditService = Depends(get_audit_service),
) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    with dbm.write_session() as db:
        row = db.get(ApiToken, token_id)
        if row is None or row.user_id != actor.user_id:
            raise NotFoundError("API Token", token_id)
        row.revoked_at = now
        audit.log(
            db,
            actor=actor.actor,
            actor_type=actor.actor_type,
            client_ip=actor.client_ip,
            action="auth.token.revoke",
            resource_type="api_token",
            resource_id=row.id,
            status="success",
            detail={"name": row.name, "actor_label": row.actor_label},
        )
    return {"status": "revoked", "id": token_id}
