"""Centralized input-safety helpers (Reaudit4 M-01 / M-02 / M-03).

* Total (never-raising) wrappers around ``urllib.parse`` ``urlparse`` / ``urljoin`` / ``.port``:
  the stdlib raises ``ValueError`` for unbalanced IPv6 brackets (``http://[::1/a``,
  ``http://exam]ple.com/``) and for non-numeric / out-of-range ports (``:abc``, ``:99999``).
* Integer bounds shared by query parameters and request schemas so that no unbounded Python
  ``int`` ever reaches SQLite (64-bit signed INTEGER → ``OverflowError`` → 500).
* Detection / scrubbing of lone UTF-16 surrogate code points (U+D800..U+DFFF) which are legal
  Python ``str`` content (e.g. from JSON ``"\\ud800"`` escapes) but cannot be encoded as UTF-8.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import ParseResult, urljoin, urlparse

# ---------------------------------------------------------------------------
# Integer bounds (M-02)
# ---------------------------------------------------------------------------
SQLITE_INT_MAX = 2**63 - 1
SQLITE_INT_MIN = -(2**63)
MAX_PAGINATION_OFFSET = 10_000_000
YEAR_FILTER_MIN = 1000
YEAR_FILTER_MAX = 2100
SORT_ORDER_MIN = -1_000_000
SORT_ORDER_MAX = 1_000_000
MAX_PAGE_NUMBER = 1_000_000
MAX_RESOURCE_VERSION = SQLITE_INT_MAX

# ---------------------------------------------------------------------------
# URL parsing (M-01)
# ---------------------------------------------------------------------------


def safe_urlparse(raw: str) -> ParseResult | None:
    """``urlparse`` that returns ``None`` instead of raising ``ValueError`` on malformed input."""
    try:
        return urlparse(raw)
    except ValueError:
        return None


def safe_urljoin(base: str, url: str) -> str | None:
    """``urljoin`` that returns ``None`` (instead of raising) for malformed base/relative URLs."""
    try:
        joined = urljoin(base, url)
    except ValueError:
        return None
    # urljoin may succeed lexically while the joined result is still unparsable
    # (e.g. a scheme-relative ``//exam]ple.com/x``); verify eagerly.
    if safe_urlparse(joined) is None:
        return None
    return joined


def safe_hostname(parsed: ParseResult) -> str | None:
    """Return lower-cased hostname or ``None`` when absent / unparsable."""
    try:
        host = parsed.hostname
    except ValueError:
        return None
    return host.strip().lower() if host else None


class InvalidPortError(ValueError):
    """Raised by :func:`safe_port` when the URL port segment is non-numeric or out of range."""


def safe_port(parsed: ParseResult) -> int | None:
    """Return explicit port (or ``None`` when absent); raise :class:`InvalidPortError` when malformed."""
    try:
        return parsed.port
    except ValueError as exc:
        raise InvalidPortError(str(exc)) from exc


# ---------------------------------------------------------------------------
# Lone UTF-16 surrogates (M-03)
# ---------------------------------------------------------------------------
SURROGATE_ERROR_MESSAGE = "Invalid Unicode surrogate character in JSON value"
_MAX_SCRUB_DEPTH = 256
_SURROGATE_RE = re.compile("[\ud800-\udfff]")


def contains_lone_surrogate(value: str) -> bool:
    """True if ``value`` contains any code point in U+D800..U+DFFF (not encodable as UTF-8).

    Python ``str`` never stores astral characters as surrogate pairs, so *any* surrogate code
    point in a ``str`` is "lone" from UTF-8's point of view.
    """
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def scrub_surrogates(value: str) -> str:
    """Replace lone surrogates with a visible ``\\udXXX`` escape so the string is UTF-8 safe."""
    if not contains_lone_surrogate(value):
        return value
    return value.encode("utf-8", errors="backslashreplace").decode("utf-8")


def replace_surrogates(value: str, replacement: str = "\ufffd") -> str:
    """Replace every surrogate code point with U+FFFD (for decoded external text, e.g. UTF-7 HTML)."""
    if not contains_lone_surrogate(value):
        return value
    return _SURROGATE_RE.sub(replacement, value)


def json_contains_lone_surrogate(value: Any) -> bool:
    """Check every ``str`` (dict keys, values, list items) of a JSON-like structure for surrogates.

    Iterative (explicit stack) so arbitrarily deep input can never raise ``RecursionError``.
    """
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            if contains_lone_surrogate(cur):
                return True
            continue
        if isinstance(cur, (dict, list, tuple)):
            if id(cur) in seen:
                continue
            seen.add(id(cur))
            if isinstance(cur, dict):
                for k, v in cur.items():
                    if isinstance(k, str) and contains_lone_surrogate(k):
                        return True
                    stack.append(v)
            else:
                stack.extend(cur)
    return False


def scrub_json_surrogates(value: Any, _depth: int = 0) -> Any:
    """Return a copy of a JSON-like structure with every lone surrogate escaped (read-side defense)."""
    if _depth > _MAX_SCRUB_DEPTH:
        return scrub_surrogates(str(value))
    if isinstance(value, str):
        return scrub_surrogates(value)
    if isinstance(value, dict):
        return {
            (scrub_surrogates(k) if isinstance(k, str) else k): scrub_json_surrogates(v, _depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [scrub_json_surrogates(item, _depth + 1) for item in value]
    if isinstance(value, tuple):
        return [scrub_json_surrogates(item, _depth + 1) for item in value]
    return value


# ---------------------------------------------------------------------------
# SQLAlchemy JSON column (de)serializers: last line of defense against DB poisoning
# ---------------------------------------------------------------------------


def db_json_serializer(obj: Any) -> str:
    """Serialize JSON columns; escape any lone surrogate so poisoned values can never be committed."""
    if json_contains_lone_surrogate(obj):
        obj = scrub_json_surrogates(obj)
    return json.dumps(obj)


def db_json_deserializer(raw: str) -> Any:
    """Deserialize JSON columns; escape lone surrogates in legacy rows so responses stay serializable."""
    value = json.loads(raw)
    if json_contains_lone_surrogate(value):
        value = scrub_json_surrogates(value)
    return value
