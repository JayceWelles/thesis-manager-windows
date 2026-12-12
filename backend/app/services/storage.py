"""Secure UUID-sharded local file storage with magic-byte, ZIP Bomb, XXE, .docm, and traversal defenses."""

from __future__ import annotations

import hashlib
import io
import math
import os
import re
import shutil
import struct
import uuid
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException
from fastapi import UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import Settings
from app.core.exceptions import AppError, SecurityError

CHUNK_SIZE = 64 * 1024  # 64 KB streaming chunks
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)
CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
FORBIDDEN_FILENAME_PATTERNS = ("..", "/", "\\")
ENCODED_DANGEROUS_PATTERNS = ("%00", "%2e%2e", "%2f", "%5c")

MACRO_INDICATORS = (
    "vbaproject.bin",
    "macroenabled",
    "vbaData.xml".lower(),
    "activex/",
)


@dataclass
class StoredBlobInfo:
    uuid_filename: str
    storage_rel_path: str
    abs_path: Path
    original_filename: str
    mime_type: str
    detected_kind: str
    size_bytes: int
    sha256: str
    width: int | None = None
    height: int | None = None
    dpi: int | None = None
    exif_stripped: bool = False


def validate_upload_filename(filename: str | None) -> str:
    """Validate uploaded filename and reject path traversal / encoded traversal / control characters."""
    if not filename or not filename.strip():
        raise SecurityError("INVALID_FILENAME", "文件名不能为空")
    raw = filename.strip()
    if CONTROL_CHAR_RE.search(raw):
        raise SecurityError("INVALID_FILENAME", "文件名包含非法控制字符或空字节")
    lower_raw = raw.lower()
    if any(p in lower_raw for p in ENCODED_DANGEROUS_PATTERNS):
        raise SecurityError("PATH_TRAVERSAL_BLOCKED", "检测到非法编码路径或空字节字符")
    for pat in FORBIDDEN_FILENAME_PATTERNS:
        if pat in raw:
            raise SecurityError(
                "PATH_TRAVERSAL_BLOCKED",
                "检测到非法路径字符（禁止路径穿越符号 .. / \\）",
            )
    stem = Path(raw).stem.lower()
    if stem in WINDOWS_RESERVED_NAMES:
        raise SecurityError("INVALID_FILENAME", "文件名命中系统保留名称")
    if len(raw) > 255:
        raise SecurityError("INVALID_FILENAME", "文件名长度不能超过 255 个字符")
    return raw


FORMAT_TO_MIME: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "BMP": "image/bmp",
    "TIFF": "image/tiff",
}
MIME_TO_FORMAT: dict[str, str] = {v: k for k, v in FORMAT_TO_MIME.items()}
MAX_IMAGE_PIXELS = 80_000_000
MAX_ANIMATED_FRAMES = 500
MAX_ANIMATED_TOTAL_PIXELS = 100_000_000
HIGH_BIT_16_MODES = frozenset({"I;16", "I;16L", "I;16B", "I;16N"})

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


def _is_symlink_or_junction(path: Path) -> bool:
    """Detect symlinks as well as Windows NTFS directory junctions (Python 3.12+)."""
    is_junction = getattr(path, "is_junction", None)
    return path.is_symlink() or (callable(is_junction) and bool(is_junction()))


def safe_resolve_under(base_dir: Path, target_path: Path) -> Path:
    """Resolve target_path and assert it strictly lies within base_dir without crossing symlinks or junctions."""
    if _is_symlink_or_junction(base_dir):
        raise SecurityError("SYMLINK_FORBIDDEN", "禁止通过符号链接或目录联接访问数据目录")
    base_resolved = base_dir.resolve()

    # Check target itself and every intermediate component inside base_dir
    if _is_symlink_or_junction(target_path):
        raise SecurityError("SYMLINK_FORBIDDEN", "禁止访问符号链接或目录联接文件")

    candidate = target_path if target_path.is_absolute() else (base_resolved / target_path)
    # Inspect non-resolved ancestors up to base_resolved for symlinks / junctions
    cur = candidate
    checked = 0
    while checked < 64:
        if _is_symlink_or_junction(cur):
            raise SecurityError("SYMLINK_FORBIDDEN", "路径中包含符号链接或目录联接，已拒绝访问")
        if cur == base_resolved or cur.parent == cur:
            break
        cur = cur.parent
        checked += 1

    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise SecurityError("PATH_TRAVERSAL_BLOCKED", "目标文件路径超出数据目录安全边界") from exc

    if resolved == base_resolved:
        raise SecurityError("PATH_TRAVERSAL_BLOCKED", "不能直接读写数据根目录")
    return resolved


def validate_docx_security(file_path: Path, settings: Settings) -> None:
    """Defend against .docm macros, Zip Slip, ZIP Bombs (header & actual stream), encrypted/corrupt ZIPs, and XXE."""
    compressed_size = max(file_path.stat().st_size, 1)
    try:
        zf = zipfile.ZipFile(file_path, "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, struct.error) as exc:
        raise SecurityError("INVALID_DOCX", "无效或损坏的 DOCX 压缩包结构", status_code=400) from exc

    with zf:
        try:
            infos = zf.infolist()
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, struct.error) as exc:
            raise SecurityError("INVALID_DOCX", "无效或损坏的 DOCX 压缩包目录", status_code=400) from exc
        if not infos:
            raise SecurityError("INVALID_DOCX", "DOCX 压缩包为空")
        if len(infos) > settings.max_docx_zip_entries:
            raise SecurityError(
                "ZIP_BOMB_DETECTED",
                f"DOCX 内部文件条目过多（{len(infos)} > {settings.max_docx_zip_entries}），疑似 ZIP 炸弹",
            )

        names_lower: set[str] = set()
        declared_uncompressed = 0
        for info in infos:
            member_name = info.filename
            norm_lower = member_name.replace("\\", "/").lower()
            names_lower.add(norm_lower)

            # Zip Slip defense
            if (
                member_name.startswith("/")
                or member_name.startswith("\\")
                or ".." in Path(member_name.replace("\\", "/")).parts
                or ":" in member_name
            ):
                raise SecurityError("ZIP_SLIP_DETECTED", "DOCX 内部包含非法路径条目（Zip Slip）")

            # Macro defense (.docm renamed to .docx)
            if any(ind in norm_lower for ind in MACRO_INDICATORS):
                raise SecurityError("MACRO_FILE_FORBIDDEN", "检测到含宏 Word 文档（VBA/Macro），已拒绝接收")

            declared_uncompressed += max(info.file_size, 0)
            if declared_uncompressed > settings.max_docx_uncompressed_bytes:
                raise SecurityError(
                    "ZIP_BOMB_DETECTED",
                    "DOCX 解压后体积超出安全上限，疑似 ZIP 炸弹",
                )

        if (
            declared_uncompressed > 1_048_576
            and (declared_uncompressed / compressed_size) > settings.max_docx_compression_ratio
        ):
            raise SecurityError(
                "ZIP_BOMB_DETECTED",
                "DOCX 压缩比超出安全阈值，疑似 ZIP 炸弹",
            )

        if "[content_types].xml" not in names_lower or "word/document.xml" not in names_lower:
            raise SecurityError("INVALID_DOCX", "文件虽为 ZIP 格式，但缺少合法 DOCX 结构")

        # Stream-verify actual decompressed bytes and XML safety (XXE + spoofed header bomb)
        actual_total = 0
        for info in infos:
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                raise SecurityError(
                    "ENCRYPTED_DOCX_UNSUPPORTED",
                    "不支持受密码保护或加密的 DOCX 文档，请先解密后再上传",
                    status_code=400,
                )
            member_lower = info.filename.replace("\\", "/").lower()
            is_xml = member_lower.endswith(".xml") or member_lower.endswith(".rels")
            buf = bytearray() if is_xml else None
            try:
                with zf.open(info, "r") as stream:
                    while True:
                        chunk = stream.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        actual_total += len(chunk)
                        if actual_total > settings.max_docx_uncompressed_bytes:
                            raise SecurityError(
                                "ZIP_BOMB_DETECTED",
                                "DOCX 实际解压体积超出安全上限，已中止解析",
                            )
                        if (
                            actual_total > 1_048_576
                            and (actual_total / compressed_size) > settings.max_docx_compression_ratio
                        ):
                            raise SecurityError(
                                "ZIP_BOMB_DETECTED",
                                "DOCX 实际压缩比超出安全阈值，已中止解析",
                            )
                        if buf is not None:
                            if len(buf) + len(chunk) > 25 * 1024 * 1024:
                                raise SecurityError("ZIP_BOMB_DETECTED", "DOCX 单个 XML 部件体积过大")
                            buf.extend(chunk)
            except SecurityError:
                raise
            except NotImplementedError as exc:
                raise SecurityError(
                    "UNSUPPORTED_DOCX_COMPRESSION",
                    f"DOCX 使用了不受支持的 ZIP 压缩算法：{exc}",
                    status_code=400,
                ) from exc
            except RuntimeError as exc:
                msg_lower = str(exc).lower()
                if "encrypted" in msg_lower or "password" in msg_lower:
                    raise SecurityError(
                        "ENCRYPTED_DOCX_UNSUPPORTED",
                        "不支持受密码保护或加密的 DOCX 文档，请先解密后再上传",
                        status_code=400,
                    ) from exc
                raise SecurityError(
                    "INVALID_DOCX",
                    f"DOCX 压缩条目解压失败：{exc}",
                    status_code=400,
                ) from exc
            except (
                zipfile.BadZipFile,
                zipfile.LargeZipFile,
                zlib.error,
                EOFError,
                OSError,
                struct.error,
            ) as exc:
                raise SecurityError(
                    "INVALID_DOCX",
                    f"DOCX 压缩流损坏或 CRC 校验失败：{exc}",
                    status_code=400,
                ) from exc

            if buf is not None and buf:
                raw_xml = bytes(buf)
                if b"<!DOCTYPE" in raw_xml.upper() or b"<!ENTITY" in raw_xml.upper():
                    raise SecurityError("XXE_FORBIDDEN", "DOCX XML 中检测到禁止的 DTD/外部实体声明（XXE 防护）")
                try:
                    DefusedET.fromstring(raw_xml)
                except DefusedXmlException as exc:
                    raise SecurityError("XXE_FORBIDDEN", f"DOCX XML 安全校验未通过：{exc}") from exc
                except Exception as exc:
                    raise SecurityError("INVALID_DOCX", f"DOCX XML 解析失败：{exc}") from exc

                if member_lower == "[content_types].xml":
                    ct_lower = raw_xml.decode("utf-8", errors="ignore").lower()
                    if "macroenabled" in ct_lower or "vbaproject" in ct_lower:
                        raise SecurityError(
                            "MACRO_FILE_FORBIDDEN",
                            "检测到启用宏的 Word 内容类型（.docm），已拒绝接收",
                        )

        if "_rels/.rels" not in names_lower:
            raise SecurityError(
                "INVALID_DOCX",
                "DOCX 缺少必需的 OOXML 关系文件 _rels/.rels，文档结构无效",
                status_code=400,
            )


def detect_magic_type(header: bytes, filename: str) -> tuple[str, str]:
    """Detect file kind and MIME type strictly from Magic Bytes (with macro/CAJ guards)."""
    ext = Path(filename).suffix.lower()

    if ext in {".docm", ".dotm", ".xlsm", ".pptm"}:
        raise SecurityError("MACRO_FILE_FORBIDDEN", f"禁止上传含宏文档格式（{ext}）")

    if ext == ".caj" or header.startswith((b"CAJ\x00", b"HN\x00\x00", b"KDH ")):
        raise AppError(
            422,
            "CAJ_FORMAT_UNSUPPORTED",
            "检测到知网 CAJ 格式文件：请先使用开源工具 caj2pdf 转换为标准 PDF 后再上传。",
            details={"recommended_tool": "caj2pdf"},
        )

    # PDF
    if header.startswith(b"%PDF-"):
        return "pdf", "application/pdf"

    # ZIP-based Office (DOCX validated later via validate_docx_security)
    if header.startswith(b"PK\x03\x04"):
        if ext in {"", ".docx"}:
            return "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        raise SecurityError(
            "UNSUPPORTED_FILE_TYPE",
            f"不支持的压缩包或文档后缀（{ext}），仅允许标准 .docx 文档",
            status_code=415,
        )

    # Images
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image", "image/gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image", "image/webp"
    if header.startswith(b"BM") and ext in {".bmp", ""}:
        return "image", "image/bmp"
    if header.startswith((b"II*\x00", b"MM\x00*")):
        return "image", "image/tiff"

    # SVG (strict XML check; served sandboxed/attachment-only)
    stripped = header.lstrip()
    if (stripped.startswith(b"<svg") or (stripped.startswith(b"<?xml") and b"<svg" in header[:2048].lower())) and ext in {".svg", ""}:
        return "image", "image/svg+xml"

    # Video
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return "video", "video/mp4"
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "video", "video/webm"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"AVI ":
        return "video", "video/x-msvideo"
    if header.startswith(b"OggS"):
        return "video", "video/ogg"

    raise SecurityError(
        "UNSUPPORTED_FILE_TYPE",
        "文件魔数（Magic Bytes）校验未通过：仅允许标准 PDF、DOCX、常见图片与视频文件",
        status_code=415,
    )


def _matches_format_header(data: bytes, fmt: str) -> bool:
    if fmt == "JPEG":
        return data.startswith(b"\xff\xd8\xff")
    if fmt == "PNG":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if fmt == "WEBP":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if fmt == "GIF":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if fmt == "BMP":
        return data.startswith(b"BM")
    if fmt == "TIFF":
        return data.startswith((b"II*\x00", b"MM\x00*"))
    return False


def _validate_image_pixel_budget(width: int, height: int, *, n_frames: int = 1) -> None:
    """Enforce strict single-frame and animated cumulative pixel limits (closes Pillow 80MP~160MP warning gap)."""
    if width <= 0 or height <= 0:
        raise SecurityError("INVALID_IMAGE", "图片尺寸无效")
    single_pixels = width * height
    if single_pixels > MAX_IMAGE_PIXELS:
        raise SecurityError(
            "INVALID_IMAGE",
            f"图片像素数超出安全上限（{single_pixels} > {MAX_IMAGE_PIXELS}），触发像素炸弹防护",
        )
    if n_frames > 1:
        if n_frames > MAX_ANIMATED_FRAMES:
            raise SecurityError("INVALID_IMAGE", f"动图帧数过多（{n_frames} > {MAX_ANIMATED_FRAMES}）")
        total_pixels = single_pixels * n_frames
        if total_pixels > MAX_ANIMATED_TOTAL_PIXELS:
            raise SecurityError(
                "INVALID_IMAGE",
                f"动图累计像素数超出安全上限（{total_pixels} > {MAX_ANIMATED_TOTAL_PIXELS}），触发像素炸弹防护",
            )


def _scale_high_bit_to_l(img: Image.Image) -> Image.Image:
    """Linearly scale high-bit-depth grayscale images (I;16*, I, I;16S, F) to 8-bit 'L' without white clamping."""
    if img.mode in HIGH_BIT_16_MODES:
        return img.convert("I").point(lambda p: p * (1.0 / 256.0), "L")
    if img.mode in ("I", "I;16S"):
        im_i = img if img.mode == "I" else img.convert("I")
        lo, hi = im_i.getextrema()
        if 0 <= lo and hi <= 255:
            return im_i.convert("L")
        if 0 <= lo and hi <= 65535:
            return im_i.point(lambda p: p * (1.0 / 256.0), "L")
        if hi > lo:
            scale = 255.0 / (hi - lo)
            return im_i.point(lambda p: (p - lo) * scale, "L")
        return Image.new("L", im_i.size, max(0, min(255, int(lo))))
    if img.mode == "F":
        lo, hi = img.getextrema()
        if not (math.isfinite(lo) and math.isfinite(hi)):
            raw_vals = list(img.getdata())
            finite_vals = [v for v in raw_vals if math.isfinite(v)]
            if not finite_vals:
                return Image.new("L", img.size, 0)
            f_lo, f_hi = min(finite_vals), max(finite_vals)
            if 0.0 <= f_lo and f_hi <= 1.0:
                scaled = [
                    int(round(max(0.0, min(1.0, v)) * 255.0)) if math.isfinite(v) else 0
                    for v in raw_vals
                ]
            elif f_hi > f_lo:
                span = f_hi - f_lo
                scaled = [
                    int(round(((v - f_lo) / span) * 255.0)) if math.isfinite(v) else 0
                    for v in raw_vals
                ]
            else:
                scaled = [0] * len(raw_vals)
            out_l = Image.new("L", img.size)
            out_l.putdata(scaled)
            return out_l
        if 0.0 <= lo and hi <= 1.0:
            return img.point(lambda p: p * 255.0).convert("L")
        if 0.0 <= lo and hi <= 255.0:
            return img.convert("L")
        if hi > lo:
            scale = 255.0 / (hi - lo)
            return img.point(lambda p: (p - lo) * scale).convert("L")
        return Image.new("L", img.size, max(0, min(255, int(round(lo)))))
    return img.convert("L")


def _convert_to_clean_i16(img: Image.Image) -> Image.Image:
    """Normalize any 16-bit grayscale mode (I;16/I;16L/I;16B/I;16N/I) to native Pillow 'I;16' without clamping."""
    if img.mode == "I;16":
        return img
    if img.mode in HIGH_BIT_16_MODES:
        # Must route via 'I': direct I;16B/I;16L -> I;16 clamps to 255 in Pillow 13.
        return img.convert("I").convert("I;16")
    if img.mode in ("I", "I;16S"):
        im_i = img if img.mode == "I" else img.convert("I")
        lo, hi = im_i.getextrema()
        if 0 <= lo and hi <= 65535:
            return im_i.convert("I;16")
        if hi > lo:
            scale = 65535.0 / (hi - lo)
            return im_i.point(lambda p: (p - lo) * scale).convert("I").convert("I;16")
        return Image.new("I;16", im_i.size, max(0, min(65535, int(lo))))
    return img.convert("I").convert("I;16")


def _rebuild_clean_raster(img: Image.Image, target_mode: str | None = None) -> Image.Image:
    """Create a brand-new pixel image with zero EXIF / ICC / XMP / TIFF tag_v2 / comment metadata."""
    desired = target_mode or img.mode
    if desired == "I;16":
        src = _convert_to_clean_i16(img)
    elif img.mode in HIGH_BIT_16_MODES or img.mode in ("I", "I;16S", "F"):
        if desired == img.mode and desired in ("I", "F"):
            src = img
        else:
            gray_8bit = _scale_high_bit_to_l(img)
            src = gray_8bit if desired == "L" else gray_8bit.convert(desired)
    else:
        src = img.convert(desired) if img.mode != desired else img
    clean = Image.new(src.mode, src.size)
    clean.paste(src)
    return clean


def _extract_safe_dpi(dpi_info: object) -> int | None:
    """Safely extract positive finite DPI integer from Pillow img.info['dpi']; return None if invalid."""
    if not isinstance(dpi_info, tuple) or len(dpi_info) < 1:
        return None
    raw_x = dpi_info[0]
    if isinstance(raw_x, bool):
        return None
    try:
        val = float(raw_x)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    if not math.isfinite(val) or not (0.0 < val <= 100000.0):
        return None
    rounded = int(round(val))
    return rounded if rounded > 0 else None


def _strip_exif_and_inspect_image(
    tmp_path: Path, mime_type: str
) -> tuple[int | None, int | None, int | None, bool, int, str, str]:
    """Validate image with Pillow, strip EXIF/GPS metadata while preserving true image format.

    Returns (width, height, dpi, exif_stripped, size_bytes, sha256, normalized_mime_type).
    """
    if mime_type == "image/svg+xml":
        raw = tmp_path.read_bytes()
        if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            raise SecurityError("XXE_FORBIDDEN", "SVG 文件包含禁止的 DTD/实体声明")
        try:
            DefusedET.fromstring(raw)
        except Exception as exc:
            raise SecurityError("INVALID_IMAGE", f"SVG 安全解析失败：{exc}") from exc
        return None, None, None, False, len(raw), hashlib.sha256(raw).hexdigest(), mime_type

    try:
        with Image.open(tmp_path) as img:
            # Explicitly reject >80MP BEFORE img.verify() decompresses pixel streams
            _validate_image_pixel_budget(img.width, img.height)
            img.verify()
        with Image.open(tmp_path) as img:
            _validate_image_pixel_budget(img.width, img.height)
            # Capture true format BEFORE exif_transpose() (which returns a copy with format=None)
            orig_fmt = (img.format or "").upper()
            if orig_fmt == "MPO":
                orig_fmt = "JPEG"
            if orig_fmt not in FORMAT_TO_MIME:
                orig_fmt = MIME_TO_FORMAT.get(mime_type, "")
            if orig_fmt not in FORMAT_TO_MIME:
                raise SecurityError("INVALID_IMAGE", f"不支持的图片编码格式：{img.format or mime_type}")

            target_fmt = orig_fmt
            out_mime = FORMAT_TO_MIME[target_fmt]

            exif_present = bool(img.getexif()) or any(
                k in img.info for k in ("exif", "xmp", "comment", "icc_profile")
            )
            dpi = _extract_safe_dpi(img.info.get("dpi"))

            out = io.BytesIO()
            is_animated = bool(getattr(img, "is_animated", False)) and getattr(img, "n_frames", 1) > 1

            if target_fmt == "GIF":
                n_frames = int(getattr(img, "n_frames", 1))
                width, height = img.size
                _validate_image_pixel_budget(width, height, n_frames=n_frames)
                if is_animated:
                    raw_loop = img.info.get("loop")
                    frames: list[Image.Image] = []
                    durations: list[int] = []
                    accumulated_pixels = 0
                    for frame_idx in range(n_frames):
                        img.seek(frame_idx)
                        _validate_image_pixel_budget(img.width, img.height)
                        accumulated_pixels += img.width * img.height
                        if accumulated_pixels > MAX_ANIMATED_TOTAL_PIXELS:
                            raise SecurityError(
                                "INVALID_IMAGE",
                                f"动图累计像素数超出安全上限（{accumulated_pixels} > {MAX_ANIMATED_TOTAL_PIXELS}），触发像素炸弹防护",
                            )
                        durations.append(int(img.info.get("duration") or 100))
                        frames.append(_rebuild_clean_raster(img, "RGBA"))
                    gif_kwargs: dict[str, object] = {
                        "format": "GIF",
                        "save_all": True,
                        "append_images": frames[1:],
                        "duration": durations,
                    }
                    if raw_loop is not None:
                        gif_kwargs["loop"] = int(raw_loop)
                    frames[0].save(out, **gif_kwargs)
                else:
                    clean = _rebuild_clean_raster(img, "RGBA" if "transparency" in img.info else "RGB")
                    clean.save(out, format="GIF")
            elif target_fmt == "WEBP" and is_animated:
                n_frames = int(getattr(img, "n_frames", 1))
                width, height = img.size
                _validate_image_pixel_budget(width, height, n_frames=n_frames)
                raw_loop = img.info.get("loop")
                frames = []
                durations = []
                accumulated_pixels = 0
                for frame_idx in range(n_frames):
                    img.seek(frame_idx)
                    _validate_image_pixel_budget(img.width, img.height)
                    accumulated_pixels += img.width * img.height
                    if accumulated_pixels > MAX_ANIMATED_TOTAL_PIXELS:
                        raise SecurityError(
                            "INVALID_IMAGE",
                            f"动图累计像素数超出安全上限（{accumulated_pixels} > {MAX_ANIMATED_TOTAL_PIXELS}），触发像素炸弹防护",
                        )
                    durations.append(int(img.info.get("duration") or 100))
                    frames.append(_rebuild_clean_raster(img, "RGBA"))
                webp_kwargs: dict[str, object] = {
                    "format": "WEBP",
                    "save_all": True,
                    "append_images": frames[1:],
                    "duration": durations,
                    "quality": 92,
                }
                if raw_loop is not None:
                    webp_kwargs["loop"] = int(raw_loop)
                frames[0].save(out, **webp_kwargs)
            else:
                img = ImageOps.exif_transpose(img)
                width, height = img.size
                _validate_image_pixel_budget(width, height)
                if target_fmt == "JPEG":
                    if img.mode in ("RGB", "L"):
                        mode = img.mode
                    elif img.mode in HIGH_BIT_16_MODES or img.mode in ("I", "I;16S", "F"):
                        mode = "L"
                    else:
                        mode = "RGB"
                    clean = _rebuild_clean_raster(img, mode)
                    clean.save(out, format="JPEG", quality=92, optimize=True)
                elif target_fmt == "PNG":
                    if img.mode in HIGH_BIT_16_MODES:
                        mode = "I;16"
                    elif img.mode == "I":
                        lo, hi = img.getextrema()
                        mode = "I;16" if (0 <= lo and hi <= 65535) else "L"
                    elif img.mode in ("I;16S", "F"):
                        mode = "L"
                    elif img.mode in ("1", "L", "LA", "RGB", "RGBA"):
                        mode = img.mode
                    elif "A" in img.getbands() or "transparency" in img.info:
                        mode = "RGBA"
                    else:
                        mode = "RGB"
                    clean = _rebuild_clean_raster(img, mode)
                    clean.save(out, format="PNG", optimize=True)
                elif target_fmt == "WEBP":
                    mode = "RGBA" if ("A" in img.getbands() or "transparency" in img.info) else "RGB"
                    clean = _rebuild_clean_raster(img, mode)
                    clean.save(out, format="WEBP", quality=92)
                elif target_fmt == "BMP":
                    if img.mode in ("RGB", "L"):
                        mode = img.mode
                    elif img.mode in HIGH_BIT_16_MODES or img.mode in ("I", "I;16S", "F"):
                        mode = "L"
                    else:
                        mode = "RGB"
                    clean = _rebuild_clean_raster(img, mode)
                    clean.save(out, format="BMP")
                else:  # TIFF: fresh pixel raster drops original tag_v2 / EXIF / GPS completely
                    if img.mode in HIGH_BIT_16_MODES:
                        mode = "I;16"
                    elif img.mode in ("I", "F"):
                        mode = img.mode
                    elif img.mode == "I;16S":
                        mode = "L"
                    elif img.mode in ("1", "L", "RGB", "RGBA"):
                        mode = img.mode
                    elif "A" in img.getbands() or "transparency" in img.info:
                        mode = "RGBA"
                    else:
                        mode = "RGB"
                    clean = _rebuild_clean_raster(img, mode)
                    clean.save(out, format="TIFF")

            cleaned_bytes = out.getvalue()
            if not _matches_format_header(cleaned_bytes, target_fmt):
                raise SecurityError("INVALID_IMAGE", "图片元数据剥离后字节头校验未通过")

            tmp_path.write_bytes(cleaned_bytes)
            new_sha = hashlib.sha256(cleaned_bytes).hexdigest()
            stripped_flag = True if (exif_present or target_fmt in ("JPEG", "PNG", "WEBP", "TIFF", "GIF", "BMP")) else False
            return width, height, dpi, stripped_flag, len(cleaned_bytes), new_sha, out_mime
    except (SecurityError, AppError):
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise SecurityError("INVALID_IMAGE", f"图片文件损坏或触发像素炸弹防护：{exc}") from exc
    except Exception as exc:
        raise SecurityError("INVALID_IMAGE", f"图片文件解析或元数据清理失败：{exc}") from exc


def _allocate_blob_path(settings: Settings, sha256_hex: str) -> tuple[str, str, Path]:
    uid = str(uuid.uuid4())
    rel_path = f"blobs/{sha256_hex[:2]}/{sha256_hex[2:4]}/{uid}"
    abs_path = safe_resolve_under(settings.resolved_data_dir, settings.resolved_data_dir / rel_path)
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    return uid, rel_path, abs_path


def save_uploaded_file(upload: UploadFile, settings: Settings) -> StoredBlobInfo:
    """Stream-validate and persist an uploaded file into UUID-sharded blob storage."""
    orig_name = validate_upload_filename(upload.filename)
    ext = Path(orig_name).suffix.lower()
    if ext in {".docm", ".dotm", ".xlsm", ".pptm"}:
        raise SecurityError("MACRO_FILE_FORBIDDEN", f"禁止上传含宏文档格式（{ext}）")

    settings.ensure_directories()
    tmp_path = safe_resolve_under(
        settings.resolved_data_dir,
        settings.tmp_dir / f"upload_{uuid.uuid4().hex}.part",
    )

    hard_cap = max(settings.max_document_bytes, settings.max_video_bytes)
    hasher = hashlib.sha256()
    header_buf = bytearray()
    total_bytes = 0

    try:
        with open(tmp_path, "wb") as out_fp:
            while True:
                chunk = upload.file.read(CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > hard_cap:
                    raise AppError(
                        413,
                        "FILE_TOO_LARGE",
                        f"上传文件超出最大允许体积上限（{hard_cap} 字节）",
                    )
                if len(header_buf) < 4096:
                    header_buf.extend(chunk[: 4096 - len(header_buf)])
                hasher.update(chunk)
                out_fp.write(chunk)

        if total_bytes == 0:
            raise AppError(400, "EMPTY_FILE", "上传文件为空")

        detected_kind, mime_type = detect_magic_type(bytes(header_buf), orig_name)

        size_limit = (
            settings.max_video_bytes if detected_kind == "video" else settings.max_document_bytes
        )
        if total_bytes > size_limit:
            raise AppError(
                413,
                "FILE_TOO_LARGE",
                f"上传文件体积（{total_bytes} 字节）超过该类型允许上限（{size_limit} 字节）",
            )

        sha256_hex = hasher.hexdigest()
        width = height = dpi = None
        exif_stripped = False

        if detected_kind == "docx":
            validate_docx_security(tmp_path, settings)
        elif detected_kind == "image":
            width, height, dpi, exif_stripped, total_bytes, sha256_hex, mime_type = (
                _strip_exif_and_inspect_image(tmp_path, mime_type)
            )

        uid, rel_path, final_path = _allocate_blob_path(settings, sha256_hex)
        shutil.move(str(tmp_path), str(final_path))
        if os.name == "posix":
            try:
                os.chmod(final_path, 0o600)
            except OSError:
                pass

        return StoredBlobInfo(
            uuid_filename=uid,
            storage_rel_path=rel_path,
            abs_path=final_path,
            original_filename=orig_name,
            mime_type=mime_type,
            detected_kind=detected_kind,
            size_bytes=total_bytes,
            sha256=sha256_hex,
            width=width,
            height=height,
            dpi=dpi,
            exif_stripped=exif_stripped,
        )
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def save_bytes_blob(
    *,
    data: bytes,
    original_filename: str,
    mime_type: str,
    detected_kind: str,
    settings: Settings,
    strip_image_exif: bool = False,
) -> StoredBlobInfo:
    """Persist validated in-memory bytes (e.g., web snapshot HTML or localized image) into UUID blob storage."""
    orig_name = validate_upload_filename(original_filename)
    settings.ensure_directories()
    tmp_path = safe_resolve_under(
        settings.resolved_data_dir,
        settings.tmp_dir / f"blob_{uuid.uuid4().hex}.part",
    )
    try:
        tmp_path.write_bytes(data)
        sha256_hex = hashlib.sha256(data).hexdigest()
        size_bytes = len(data)
        width = height = dpi = None
        exif_stripped = False

        if strip_image_exif and detected_kind == "image":
            width, height, dpi, exif_stripped, size_bytes, sha256_hex, mime_type = (
                _strip_exif_and_inspect_image(tmp_path, mime_type)
            )

        uid, rel_path, final_path = _allocate_blob_path(settings, sha256_hex)
        shutil.move(str(tmp_path), str(final_path))
        if os.name == "posix":
            try:
                os.chmod(final_path, 0o600)
            except OSError:
                pass

        return StoredBlobInfo(
            uuid_filename=uid,
            storage_rel_path=rel_path,
            abs_path=final_path,
            original_filename=orig_name,
            mime_type=mime_type,
            detected_kind=detected_kind,
            size_bytes=size_bytes,
            sha256=sha256_hex,
            width=width,
            height=height,
            dpi=dpi,
            exif_stripped=exif_stripped,
        )
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def resolve_blob_path(settings: Settings, storage_rel_path: str) -> Path:
    """Safely resolve a stored relative blob path within DATA_DIR."""
    if storage_rel_path.startswith("/") or ".." in Path(storage_rel_path).parts:
        raise SecurityError("PATH_TRAVERSAL_BLOCKED", "非法存储路径")
    return safe_resolve_under(
        settings.resolved_data_dir,
        settings.resolved_data_dir / storage_rel_path,
    )


def delete_blob_file(settings: Settings, storage_rel_path: str) -> None:
    try:
        abs_path = resolve_blob_path(settings, storage_rel_path)
        if abs_path.exists() and abs_path.is_file():
            abs_path.unlink()
    except OSError:
        pass


def iter_file_range(file_path: Path, start: int, end: int, chunk_size: int = CHUNK_SIZE) -> Iterator[bytes]:
    """Yield file byte chunks in [start, end] inclusive without loading file into RAM."""
    with open(file_path, "rb") as fp:
        fp.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = fp.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
