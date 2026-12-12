"""Persistent login rate limiting with exponential backoff."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.entities import LoginRateLimit

FREE_ATTEMPTS = 3
MAX_BACKOFF_SECONDS = 900  # 15 minutes cap
WINDOW_RESET_MINUTES = 30


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _keys_for(client_ip: str, username: str, peer_ip: str | None = None) -> list[str]:
    keys = ["global:login", f"ip:{client_ip}"]
    if peer_ip:
        peer_key = f"peer:{peer_ip}"
        if peer_key not in keys:
            keys.append(peer_key)
    norm_user = username.strip().lower()
    if norm_user:
        keys.append(f"user:{norm_user}")
    return keys


def check_login_allowed(
    db: Session,
    client_ip: str,
    username: str,
    peer_ip: str | None = None,
) -> tuple[bool, int]:
    """Check whether login attempt is currently rate-limited. Returns (allowed, retry_after_sec)."""
    now = datetime.now(timezone.utc)
    max_retry = 0
    for key in _keys_for(client_ip, username, peer_ip=peer_ip):
        rec = db.get(LoginRateLimit, key)
        if not rec:
            continue
        locked_until = _as_utc(rec.locked_until)
        if locked_until and locked_until > now:
            remaining = int((locked_until - now).total_seconds()) + 1
            if remaining > max_retry:
                max_retry = remaining
    if max_retry > 0:
        return False, max_retry
    return True, 0


def record_login_failure(
    db: Session,
    client_ip: str,
    username: str,
    peer_ip: str | None = None,
) -> int:
    """Increment failure counter and apply exponential backoff. Returns retry_after_sec if locked."""
    now = datetime.now(timezone.utc)
    retry_after = 0
    for key in _keys_for(client_ip, username, peer_ip=peer_ip):
        rec = db.get(LoginRateLimit, key)
        if rec is None:
            rec = LoginRateLimit(
                key=key,
                failure_count=1,
                first_failure_at=now,
                locked_until=None,
                updated_at=now,
            )
            db.add(rec)
        else:
            updated_at = _as_utc(rec.updated_at) or now
            if now - updated_at > timedelta(minutes=WINDOW_RESET_MINUTES):
                rec.failure_count = 1
                rec.first_failure_at = now
                rec.locked_until = None
            else:
                rec.failure_count += 1
            rec.updated_at = now

        if rec.failure_count > FREE_ATTEMPTS:
            exponent = rec.failure_count - FREE_ATTEMPTS
            delay = min(2**exponent, MAX_BACKOFF_SECONDS)
            rec.locked_until = now + timedelta(seconds=delay)
            retry_after = max(retry_after, delay)
    return retry_after


def clear_login_failures(
    db: Session,
    client_ip: str,
    username: str,
    peer_ip: str | None = None,
) -> None:
    """Reset failure counters upon successful authentication."""
    for key in _keys_for(client_ip, username, peer_ip=peer_ip):
        rec = db.get(LoginRateLimit, key)
        if rec is not None:
            db.delete(rec)
