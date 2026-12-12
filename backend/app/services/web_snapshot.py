"""SSRF-hardened offline web snapshot fetcher, HTML sanitizer (nh3), and Markdown extractor."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpcore
import httpx
import nh3
from bs4 import BeautifulSoup, Tag

from app.core.config import Settings
from app.core.exceptions import AppError, SecurityError
from app.core.input_safety import (
    InvalidPortError,
    replace_surrogates,
    safe_hostname,
    safe_port,
    safe_urljoin,
    safe_urlparse,
)
from app.services.storage import detect_magic_type

logger = logging.getLogger("thesis_manager.web_snapshot")

BLOCKED_NETWORKS = (
    # IPv4 private, loopback, CGNAT (Tailscale), link-local, unspecified, docs, multicast, reserved
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # Tailscale / RFC 6598 CGNAT
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local / Cloud metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    # IPv6 loopback, unspecified, ULA (Tailscale IPv6), link-local, multicast, NAT64, docs
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("100::/64"),
    ipaddress.ip_network("2001:db8::/32"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)

ALLOWED_WEB_PORTS = frozenset({80, 443, 8080, 8443})
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
ALLOWED_HTML_TAGS = {
    "article",
    "section",
    "div",
    "p",
    "br",
    "hr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ul",
    "ol",
    "li",
    "blockquote",
    "pre",
    "code",
    "strong",
    "b",
    "em",
    "i",
    "u",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "a",
    "img",
    "figure",
    "figcaption",
    "span",
}
ALLOWED_HTML_ATTRIBUTES = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title"},
    "th": {"colspan", "rowspan"},
    "td": {"colspan", "rowspan"},
}


@dataclass
class LocalizedImage:
    original_url: str
    filename: str
    mime_type: str
    data: bytes


@dataclass
class WebSnapshotResult:
    final_url: str
    title: str
    authors: list[str]
    year: int | None
    abstract: str
    sanitized_html: str
    markdown: str
    plain_text: str
    fetched_at: datetime
    accessed_date: str
    images: list[LocalizedImage] = field(default_factory=list)


def is_ip_blocked(ip_str: str) -> bool:
    """Return True if IP address falls in any loopback, private, CGNAT, link-local, or reserved range."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        if is_ip_blocked(str(ip.ipv4_mapped)):
            return True

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True

    for net in BLOCKED_NETWORKS:
        if ip.version == net.version and ip in net:
            return True
    return False


def validate_ssrf_url(url: str) -> tuple[str, str, int]:
    """Validate URL scheme, host, port, and resolve DNS blocking all private/special ranges.

    Returns (normalized_url, pinned_public_ip, port).
    """
    if not url or not url.strip():
        raise SecurityError("SSRF_INVALID_URL", "URL 不能为空")
    raw = url.strip()
    # Reaudit4 M-01: urlparse raises ValueError on unbalanced IPv6 brackets / bad bracketed host.
    parsed = safe_urlparse(raw)
    if parsed is None:
        raise SecurityError("SSRF_INVALID_URL", "URL 格式非法（主机名方括号不匹配或无法解析）")

    if parsed.scheme.lower() not in ("http", "https"):
        raise SecurityError(
            "SSRF_SCHEME_BLOCKED",
            f"SSRF 防护：仅允许 http/https 协议，已拦截 '{parsed.scheme or 'unknown'}'",
        )
    if parsed.username or parsed.password:
        raise SecurityError("SSRF_INVALID_URL", "URL 不允许包含内嵌认证凭据")

    hostname = safe_hostname(parsed) or ""
    if not hostname:
        raise SecurityError("SSRF_INVALID_URL", "URL 缺少合法主机名")
    if hostname in ("localhost", "localhost.localdomain") or hostname.endswith(".local") or hostname.endswith(".internal"):
        raise SecurityError("SSRF_HOST_BLOCKED", f"SSRF 防护：禁止访问本地/内网主机名 '{hostname}'")

    # Reaudit4 M-01: .port raises ValueError for non-numeric or out-of-range (>65535) ports.
    try:
        explicit_port = safe_port(parsed)
    except InvalidPortError as exc:
        raise SecurityError("SSRF_INVALID_URL", "URL 端口非法（非数字或超出 0-65535 范围）") from exc
    port = explicit_port or (443 if parsed.scheme.lower() == "https" else 80)
    if port not in ALLOWED_WEB_PORTS:
        raise SecurityError("SSRF_PORT_BLOCKED", f"SSRF 防护：禁止访问非标准 Web 端口 {port}")

    # Direct IP literal check before DNS
    try:
        literal_ip = ipaddress.ip_address(hostname)
        if is_ip_blocked(str(literal_ip)):
            raise SecurityError(
                "SSRF_IP_BLOCKED",
                f"SSRF 防护：禁止访问私网/回环/保留网段地址 ({literal_ip})",
            )
        return raw, str(literal_ip), port
    except ValueError:
        pass

    # Resolve DNS and validate ALL returned addresses (defense against multi-record & DNS tricks)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, ValueError) as exc:
        # UnicodeError: invalid IDNA label (e.g. empty label "a..b"); ValueError: embedded NUL etc.
        raise AppError(400, "DNS_RESOLUTION_FAILED", f"域名解析失败：{hostname}") from exc

    if not addr_infos:
        raise AppError(400, "DNS_RESOLUTION_FAILED", f"域名未解析到有效 IP：{hostname}")

    resolved_ips: list[str] = []
    for info in addr_infos:
        sockaddr = info[4]
        ip_str = str(sockaddr[0]).split("%")[0]
        if is_ip_blocked(ip_str):
            raise SecurityError(
                "SSRF_IP_BLOCKED",
                f"SSRF 防护：目标域名 '{hostname}' 解析到禁止访问的内网/特殊 IP ({ip_str})",
            )
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    return raw, resolved_ips[0], port


class _PinnedIPBackend(httpcore.SyncBackend):
    """Forces TCP connection to a pre-validated IP to eliminate DNS rebinding TOCTOU."""

    def __init__(self, pinned_ip: str) -> None:
        super().__init__()
        self._pinned_ip = pinned_ip

    def connect_tcp(self, host: str, port: int, timeout=None, local_address=None, socket_options=None):
        return super().connect_tcp(
            self._pinned_ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


def _ssrf_safe_get(
    url: str,
    *,
    settings: Settings,
    max_bytes: int,
    transport: httpx.BaseTransport | None = None,
) -> tuple[str, bytes, str]:
    """Perform an SSRF-safe HTTP GET with per-redirect DNS/IP re-validation and streaming size cap."""
    current_url = url
    visited: set[str] = set()

    for hop in range(settings.web_snapshot_max_redirects + 1):
        normalized_url, pinned_ip, _port = validate_ssrf_url(current_url)
        if normalized_url in visited:
            raise AppError(400, "REDIRECT_LOOP", "检测到重定向循环")
        visited.add(normalized_url)

        req_transport = transport
        if req_transport is None:
            req_transport = httpx.HTTPTransport(retries=0)
            req_transport._pool._network_backend = _PinnedIPBackend(pinned_ip)  # type: ignore[attr-defined]

        try:
            with httpx.Client(
                transport=req_transport,
                follow_redirects=False,
                trust_env=False,
                timeout=httpx.Timeout(
                    connect=5.0,
                    read=settings.web_snapshot_timeout_seconds,
                    write=5.0,
                    pool=5.0,
                ),
                headers={"User-Agent": "ThesisManager-OfflineArchiver/1.0"},
            ) as client:
                with client.stream("GET", normalized_url) as resp:
                    if resp.status_code in REDIRECT_STATUSES:
                        loc = resp.headers.get("location", "").strip()
                        if not loc:
                            raise AppError(502, "INVALID_REDIRECT", "目标返回空重定向地址")
                        if hop >= settings.web_snapshot_max_redirects:
                            raise AppError(400, "TOO_MANY_REDIRECTS", "网页重定向次数超过上限")
                        # Reaudit4 M-01: urljoin raises ValueError on malformed Location
                        # (e.g. "http://exam]ple.com/x", "//exam]ple.com/x"); reject as fetch failure.
                        next_url = safe_urljoin(normalized_url, loc)
                        if next_url is None:
                            raise AppError(
                                502,
                                "INVALID_REDIRECT",
                                "目标返回无法解析的非法重定向地址（Location）",
                            )
                        current_url = next_url
                        continue

                    if resp.status_code >= 400:
                        raise AppError(
                            502,
                            "UPSTREAM_HTTP_ERROR",
                            f"抓取网页失败：上游返回状态码 {resp.status_code}",
                        )

                    content_type = resp.headers.get("content-type", "")
                    buf = bytearray()
                    for chunk in resp.iter_bytes(65536):
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            raise AppError(
                                413,
                                "SNAPSHOT_TOO_LARGE",
                                f"抓取内容体积超过上限（{max_bytes} 字节）",
                            )
                    return normalized_url, bytes(buf), content_type
        except (SecurityError, AppError):
            raise
        except httpx.InvalidURL as exc:
            # httpx.InvalidURL is NOT an httpx.HTTPError subclass; never let it escape as 500.
            raise AppError(502, "FETCH_FAILED", f"抓取目标 URL 失败：URL 无效（{exc}）") from exc
        except httpx.HTTPError as exc:
            raise AppError(502, "FETCH_FAILED", f"抓取目标 URL 失败：{exc}") from exc

    raise AppError(400, "TOO_MANY_REDIRECTS", "网页重定向次数超过上限")


def _dom_to_markdown(root: Tag) -> str:
    """Convert sanitized HTML root into readable Markdown."""
    lines: list[str] = []
    for elem in root.descendants:
        if not isinstance(elem, Tag):
            continue
        name = elem.name.lower()
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(name[1])
            txt = elem.get_text(" ", strip=True)
            if txt:
                lines.append(f"\n{'#' * level} {txt}\n")
        elif name == "p":
            txt = elem.get_text(" ", strip=True)
            if txt:
                lines.append(f"{txt}\n")
        elif name == "li":
            txt = elem.get_text(" ", strip=True)
            if txt:
                lines.append(f"- {txt}")
        elif name == "blockquote":
            txt = elem.get_text(" ", strip=True)
            if txt:
                lines.append(f"> {txt}\n")
        elif name == "pre":
            txt = elem.get_text()
            if txt.strip():
                lines.append(f"\n```\n{txt.strip()}\n```\n")
    md = "\n".join(lines).strip()
    if not md:
        md = root.get_text("\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", md)


def fetch_web_snapshot(
    url: str,
    *,
    settings: Settings,
    localize_images: bool = True,
    transport: httpx.BaseTransport | None = None,
) -> WebSnapshotResult:
    """Fetch a webpage safely (SSRF protected), sanitize HTML, localize images, extract Markdown."""
    final_url, raw_bytes, content_type = _ssrf_safe_get(
        url,
        settings=settings,
        max_bytes=settings.web_snapshot_max_bytes,
        transport=transport,
    )

    # Decode HTML cleanly
    encoding = "utf-8"
    m_cs = re.search(r"charset=([A-Za-z0-9_\-]+)", content_type, re.I)
    if m_cs:
        encoding = m_cs.group(1)
    try:
        html_text = raw_bytes.decode(encoding, errors="replace")
    except LookupError:
        html_text = raw_bytes.decode("utf-8", errors="replace")
    # Reaudit4 M-03 (defense in depth): some codecs (e.g. charset=utf-7 "+2AA-") decode to lone
    # UTF-16 surrogates that can neither be sanitized by nh3 nor stored/serialized as UTF-8.
    html_text = replace_surrogates(html_text)

    soup = BeautifulSoup(html_text, "html.parser")

    # Metadata extraction
    title = ""
    og_title = soup.find("meta", attrs={"property": "og:title"})
    if og_title and og_title.get("content"):
        title = str(og_title["content"]).strip()
    elif soup.title and soup.title.string:
        title = soup.title.string.strip()

    authors: list[str] = []
    meta_author = soup.find("meta", attrs={"name": re.compile(r"^author$", re.I)})
    if meta_author and meta_author.get("content"):
        authors = [a.strip() for a in re.split(r"[;；,，]", str(meta_author["content"])) if a.strip()]

    abstract = ""
    meta_desc = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)}) or soup.find(
        "meta", attrs={"property": "og:description"}
    )
    if meta_desc and meta_desc.get("content"):
        abstract = str(meta_desc["content"]).strip()[:1500]

    year: int | None = None
    meta_time = soup.find("meta", attrs={"property": "article:published_time"}) or soup.find(
        "meta", attrs={"name": re.compile(r"date|pubdate", re.I)}
    )
    if meta_time and meta_time.get("content"):
        m_y = re.search(r"\b((?:19|20)\d{2})\b", str(meta_time["content"]))
        if m_y:
            year = int(m_y.group(1))

    # Strip active/unsafe/boilerplate elements
    for tag in soup.find_all(["script", "style", "noscript", "iframe", "object", "embed", "form", "svg"]):
        tag.decompose()

    main_node = soup.find("article") or soup.find("main") or soup.body or soup
    if not title:
        h1 = main_node.find("h1")
        if h1:
            title = h1.get_text(" ", strip=True)[:300]
    if not title:
        title = final_url

    # Localize images safely through the SAME SSRF protection;
    # strip src on any non-localized <img> (over-quota, localize_images=False, non-image, SVG, or error)
    # so archived HTML never retains relative internal paths or external URLs.
    localized_images: list[LocalizedImage] = []
    img_tags = main_node.find_all("img")
    if localize_images and settings.web_snapshot_max_images > 0:
        for img_tag in img_tags:
            if len(localized_images) >= settings.web_snapshot_max_images:
                img_tag.attrs.pop("src", None)
                continue
            src = str(img_tag.get("src") or "").strip()
            if not src or src.startswith("data:"):
                img_tag.attrs.pop("src", None)
                continue
            # Reaudit4 M-01: a malformed <img src> (e.g. "http://[::1/broken.jpg") makes urljoin
            # raise ValueError; strip only this image's src and keep archiving the page.
            abs_img_url = safe_urljoin(final_url, src)
            if abs_img_url is None:
                img_tag.attrs.pop("src", None)
                logger.debug("Skipped image localization for malformed src: %r", src[:200])
                continue
            try:
                _img_final, img_bytes, _img_ct = _ssrf_safe_get(
                    abs_img_url,
                    settings=settings,
                    max_bytes=settings.web_snapshot_max_image_bytes,
                    transport=transport,
                )
                # Pass empty filename so magic-byte detection accepts valid .bmp images
                # regardless of URL path/extension (storage.py allows ext in {".bmp", ""}).
                kind, mime = detect_magic_type(img_bytes[:4096], "")
                if kind != "image" or mime == "image/svg+xml":
                    img_tag.attrs.pop("src", None)
                    continue
                ext = mime.split("/")[-1].replace("jpeg", "jpg")
                placeholder = f"https://local-snapshot.invalid/img/{len(localized_images)}"
                img_tag["src"] = placeholder
                localized_images.append(
                    LocalizedImage(
                        original_url=abs_img_url,
                        filename=f"snapshot_img_{len(localized_images)}.{ext}",
                        mime_type=mime,
                        data=img_bytes,
                    )
                )
            except (SecurityError, AppError, OSError, ValueError, httpx.InvalidURL) as exc:
                # Never fail whole snapshot for one broken/blocked subresource image;
                # strip remote src so offline preview cannot attempt external requests.
                img_tag.attrs.pop("src", None)
                logger.debug("Skipped image localization for %s: %s", abs_img_url, exc)
    else:
        for img_tag in img_tags:
            img_tag.attrs.pop("src", None)

    raw_fragment = str(main_node)
    sanitized_html = nh3.clean(
        raw_fragment,
        tags=ALLOWED_HTML_TAGS,
        attributes=ALLOWED_HTML_ATTRIBUTES,
        url_schemes={"http", "https"},
        strip_comments=True,
    )
    clean_soup = BeautifulSoup(sanitized_html, "html.parser")
    markdown = _dom_to_markdown(clean_soup)
    plain_text = re.sub(r"\s+", " ", clean_soup.get_text(" ", strip=True))
    now = datetime.now(timezone.utc)
    if year is None:
        year = now.year

    return WebSnapshotResult(
        final_url=final_url,
        title=title[:500],
        authors=authors,
        year=year,
        abstract=abstract or plain_text[:300],
        sanitized_html=sanitized_html,
        markdown=markdown,
        plain_text=plain_text,
        fetched_at=now,
        accessed_date=now.strftime("%Y-%m-%d"),
        images=localized_images,
    )
