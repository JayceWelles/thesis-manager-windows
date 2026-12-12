"""Cryptographic helpers: Argon2id hashing, strong password policy, token utilities."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# OWASP recommended Argon2id parameters
_password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# Pre-computed dummy hash for constant-time user-not-found login resistance
_DUMMY_HASH = _password_hasher.hash("Dummy-Constant-Time-Guard!987654321")

COMMON_WEAK_PASSWORDS = frozenset(
    {
        "admin1234567",
        "password1234",
        "123456789012",
        "qwertyuiop12",
        "thesis123456",
        "admin@123456",
        "password@123",
    }
)


def validate_password_strength(password: str) -> tuple[bool, str]:
    """Enforce high-strength password policy."""
    if not isinstance(password, str):
        return False, "密码必须为字符串"
    if len(password) < 12:
        return False, "密码长度至少需要 12 个字符"
    if len(password) > 128:
        return False, "密码长度不能超过 128 个字符"
    if password.lower() in COMMON_WEAK_PASSWORDS:
        return False, "密码过于常见，请设置更高强度的口令"

    has_upper = bool(re.search(r"[A-Z]", password))
    has_lower = bool(re.search(r"[a-z]", password))
    has_digit = bool(re.search(r"\d", password))
    has_special = bool(re.search(r"[^A-Za-z0-9]", password))
    classes = sum((has_upper, has_lower, has_digit, has_special))

    if classes < 3:
        return False, "密码必须包含大写字母、小写字母、数字、特殊字符中的至少 3 类"
    return True, ""


def hash_password(password: str) -> str:
    """Hash a password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password_hash: str | None, candidate: str) -> bool:
    """Verify password in constant-ish time, including dummy verification if user missing."""
    if len(candidate) > 128:
        return False
    target_hash = password_hash if password_hash else _DUMMY_HASH
    try:
        verified = _password_hasher.verify(target_hash, candidate)
        return bool(verified and password_hash is not None)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _password_hasher.check_needs_rehash(password_hash)


def hash_token(raw_token: str) -> str:
    """Hash high-entropy random tokens with SHA-256 for safe DB storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def generate_api_token() -> tuple[str, str, str]:
    """Generate a high-entropy scoped API token: (raw_token, display_prefix, sha256_hash)."""
    raw = f"tm_live_{secrets.token_urlsafe(36)}"
    prefix = raw[:14]
    return raw, prefix, hash_token(raw)


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
