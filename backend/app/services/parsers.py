"""Permissive-licensed document metadata & text parsers (pypdf + pdfplumber + pypdfium2 + python-docx)."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
import logging
from pathlib import Path

import docx
import pdfplumber
import pypdf
import pypdfium2 as pdfium

from app.core.exceptions import AppError
from app.core.input_safety import replace_surrogates

logger = logging.getLogger("thesis_manager.parsers")

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
PDF_DATE_YEAR_RE = re.compile(r"(?:D:)?((?:19|20)\d{2})")
CN_ABSTRACT_RE = re.compile(r"(?:摘\s*要|内容提要)\s*[：:]\s*(.+?)(?=\n\s*(?:关键词|关键字|Abstract|1[\.、\s]|一、)|\Z)", re.S)
EN_ABSTRACT_RE = re.compile(r"\bAbstract\s*[:：]?\s*(.+?)(?=\n\s*(?:Keywords|Key words|1[\.\s]|Introduction)|\Z)", re.S | re.I)
CN_KEYWORDS_RE = re.compile(r"(?:关键词|关键字)\s*[：:]\s*([^\n]+)")
EN_KEYWORDS_RE = re.compile(r"(?:Keywords|Key words)\s*[：:]\s*([^\n]+)", re.I)
PAGE_NUM_RE = re.compile(r"^[-—\s]*\d{1,4}[-—\s]*$")
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")


@dataclass
class ExtractedDocument:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    abstract: str = ""
    keywords: list[str] = field(default_factory=list)
    doi: str = ""
    language: str = "zh"
    page_count: int | None = None
    full_text: str = ""


def _scrub_document_surrogates(doc: ExtractedDocument) -> ExtractedDocument:
    """Reaudit4 M-03 (defense in depth): replace lone UTF-16 surrogates that broken PDF ToUnicode
    maps / DOCX properties may yield, so extracted text can always be stored as UTF-8."""
    doc.title = replace_surrogates(doc.title)
    doc.abstract = replace_surrogates(doc.abstract)
    doc.doi = replace_surrogates(doc.doi)
    doc.language = replace_surrogates(doc.language)
    doc.full_text = replace_surrogates(doc.full_text)
    doc.authors = [replace_surrogates(a) for a in doc.authors]
    doc.keywords = [replace_surrogates(k) for k in doc.keywords]
    return doc


def _split_authors(raw: str) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[;；,，、]|(?:\band\b)", raw)
    return [p.strip() for p in parts if p and p.strip()][:20]


def _split_keywords(raw: str) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[;；,，、|/]+|\s{2,}", raw)
    return [p.strip().rstrip("。.") for p in parts if p and p.strip()][:20]


def _detect_language(text: str) -> str:
    if not text:
        return "zh"
    cjk_count = len(CJK_CHAR_RE.findall(text[:4000]))
    return "zh" if cjk_count >= 10 else "en"


def _join_wrapped_lines(lines: list[str]) -> str:
    """Merge cross-line hyphenated English words and wrapped CJK lines while keeping paragraphs."""
    paragraphs: list[str] = []
    buf = ""
    for line in lines:
        s = line.strip()
        if not s:
            if buf:
                paragraphs.append(buf)
                buf = ""
            continue
        if not buf:
            buf = s
        elif buf.endswith("-") and len(buf) >= 2 and buf[-2].isalpha() and s[0].isalpha():
            buf = buf[:-1] + s
        elif CJK_CHAR_RE.search(buf[-1]) and CJK_CHAR_RE.search(s[0]):
            buf = buf + s
        else:
            buf = buf + " " + s
    if buf:
        paragraphs.append(buf)
    return "\n\n".join(paragraphs)


def _extract_page_layout_lines(page: pdfplumber.page.Page) -> list[str]:
    """Extract text with simple two-column academic PDF gutter detection."""
    width = float(page.width or 0)
    height = float(page.height or 0)
    if width <= 0 or height <= 0:
        raw = page.extract_text() or ""
        return raw.splitlines()

    words = page.extract_words(use_text_flow=False, keep_blank_chars=False)
    if not words:
        raw = page.extract_text() or ""
        return raw.splitlines()

    # Check if a clear middle vertical gutter exists (45%-55% of page width)
    mid_lo, mid_hi = width * 0.45, width * 0.55
    left_words = [w for w in words if float(w["x1"]) <= mid_hi]
    right_words = [w for w in words if float(w["x0"]) >= mid_lo]
    spanning_words = [w for w in words if float(w["x0"]) < mid_lo and float(w["x1"]) > mid_hi]

    is_two_column = (
        len(left_words) >= 20
        and len(right_words) >= 20
        and len(spanning_words) <= max(4, int(len(words) * 0.06))
    )

    if is_two_column:
        left_crop = page.crop((0, 0, width * 0.5, height))
        right_crop = page.crop((width * 0.5, 0, width, height))
        left_text = left_crop.extract_text() or ""
        right_text = right_crop.extract_text() or ""
        return left_text.splitlines() + [""] + right_text.splitlines()

    raw = page.extract_text() or ""
    return raw.splitlines()


def _denoise_headers_footers(pages_lines: list[list[str]]) -> list[str]:
    """Remove repetitive running headers/footers and standalone page numbers across pages."""
    if len(pages_lines) <= 2:
        merged: list[str] = []
        for pl in pages_lines:
            for line in pl:
                if not PAGE_NUM_RE.match(line.strip()):
                    merged.append(line)
            merged.append("")
        return merged

    edge_counter: Counter[str] = Counter()
    for pl in pages_lines:
        non_empty = [ln.strip() for ln in pl if ln.strip()]
        if not non_empty:
            continue
        edge_counter[non_empty[0]] += 1
        if len(non_empty) > 1:
            edge_counter[non_empty[-1]] += 1

    threshold = max(2, int(len(pages_lines) * 0.5))
    noisy_edges = {line for line, cnt in edge_counter.items() if cnt >= threshold and len(line) <= 80}

    cleaned: list[str] = []
    for pl in pages_lines:
        non_empty_indices = [i for i, ln in enumerate(pl) if ln.strip()]
        first_idx = non_empty_indices[0] if non_empty_indices else -1
        last_idx = non_empty_indices[-1] if non_empty_indices else -1
        for idx, line in enumerate(pl):
            s = line.strip()
            if PAGE_NUM_RE.match(s):
                continue
            if idx in (first_idx, last_idx) and s in noisy_edges:
                continue
            cleaned.append(line)
        cleaned.append("")
    return cleaned


def _extract_heuristics(full_text: str, doc: ExtractedDocument) -> None:
    sample = full_text[:8000]
    if not doc.doi:
        m = DOI_RE.search(sample)
        if m:
            doc.doi = m.group(1).rstrip(".,;)")

    if not doc.abstract:
        m = CN_ABSTRACT_RE.search(sample) or EN_ABSTRACT_RE.search(sample)
        if m:
            doc.abstract = re.sub(r"\s+", " ", m.group(1)).strip()[:2000]

    if not doc.keywords:
        m = CN_KEYWORDS_RE.search(sample) or EN_KEYWORDS_RE.search(sample)
        if m:
            doc.keywords = _split_keywords(m.group(1))

    if not doc.year:
        m = YEAR_RE.search(sample[:2000])
        if m:
            yr = int(m.group(1))
            if 1900 <= yr <= 2100:
                doc.year = yr

    if not doc.title:
        for line in sample.splitlines()[:15]:
            cand = line.strip()
            if 4 <= len(cand) <= 180 and not PAGE_NUM_RE.match(cand):
                doc.title = cand
                break

    doc.language = _detect_language(full_text)


def extract_pdf_metadata_and_text(file_path: Path, fallback_filename: str = "") -> ExtractedDocument:
    """Extract metadata and layout-cleaned full text using pypdf + pdfplumber + pypdfium2."""
    doc = ExtractedDocument()

    # 1. PDF info metadata via pypdf
    try:
        reader = pypdf.PdfReader(str(file_path))
        doc.page_count = len(reader.pages)
        meta = reader.metadata
        if meta:
            raw_title = str(meta.get("/Title") or "").strip()
            if raw_title and raw_title.lower() not in {"untitled", "microsoft word"}:
                doc.title = raw_title[:500]
            raw_author = str(meta.get("/Author") or "").strip()
            if raw_author:
                doc.authors = _split_authors(raw_author)
            raw_subject = str(meta.get("/Subject") or "").strip()
            if raw_subject:
                doc.abstract = raw_subject[:2000]
            raw_kw = str(meta.get("/Keywords") or "").strip()
            if raw_kw:
                doc.keywords = _split_keywords(raw_kw)
            raw_date = str(meta.get("/CreationDate") or meta.get("/ModDate") or "").strip()
            m_yr = PDF_DATE_YEAR_RE.search(raw_date)
            if m_yr:
                yr = int(m_yr.group(1))
                if 1900 <= yr <= 2100:
                    doc.year = yr
    except Exception as exc:
        logger.debug("pypdf metadata extraction skipped: %s", exc)

    # 2. Layout-aware extraction via pdfplumber (dual-column + header/footer denoising)
    pages_lines: list[list[str]] = []
    try:
        with pdfplumber.open(str(file_path)) as pdf:
            if doc.page_count is None:
                doc.page_count = len(pdf.pages)
            for page in pdf.pages[:300]:
                pages_lines.append(_extract_page_layout_lines(page))
    except Exception as exc:
        logger.debug("pdfplumber extraction skipped: %s", exc)
        pages_lines = []

    if pages_lines:
        cleaned_lines = _denoise_headers_footers(pages_lines)
        doc.full_text = _join_wrapped_lines(cleaned_lines)

    # 3. Fast fallback via pypdfium2 if pdfplumber yielded empty text
    if not doc.full_text.strip():
        try:
            pdf_doc = pdfium.PdfDocument(str(file_path))
            try:
                if doc.page_count is None:
                    doc.page_count = len(pdf_doc)
                extracted_pages: list[str] = []
                for idx in range(min(len(pdf_doc), 300)):
                    page = pdf_doc[idx]
                    textpage = page.get_textpage()
                    extracted_pages.append(textpage.get_text_bounded())
                    textpage.close()
                    page.close()
                doc.full_text = _join_wrapped_lines("\n".join(extracted_pages).splitlines())
            finally:
                pdf_doc.close()
        except Exception as exc:
            logger.debug("pypdfium2 fallback skipped: %s", exc)

    if doc.full_text:
        _extract_heuristics(doc.full_text, doc)

    if not doc.title and fallback_filename:
        doc.title = Path(fallback_filename).stem
    return _scrub_document_surrogates(doc)


def _is_default_docx_template_timestamp(dt) -> bool:
    """Detect python-docx's built-in blank template creation date (2013-12-23 23:15 UTC)."""
    if dt is None:
        return False
    return (
        dt.year == 2013
        and dt.month == 12
        and dt.day == 23
        and dt.hour == 23
        and dt.minute == 15
    )


def extract_docx_metadata_and_text(file_path: Path, fallback_filename: str = "") -> ExtractedDocument:
    """Extract metadata, paragraphs, and table text from a pre-validated .docx file."""
    doc = ExtractedDocument()
    try:
        document = docx.Document(str(file_path))
    except Exception as exc:
        raise AppError(
            400,
            "INVALID_DOCX",
            f"无效或损坏的 DOCX 文档结构，无法解析：{exc}",
        ) from exc

    fallback_created = None
    fallback_modified = None
    try:
        props = document.core_properties
        if props:
            if props.title and props.title.strip():
                doc.title = props.title.strip()[:500]
            if props.author and props.author.strip():
                doc.authors = _split_authors(props.author.strip())
            if props.subject and props.subject.strip():
                doc.abstract = props.subject.strip()[:2000]
            if props.keywords and props.keywords.strip():
                doc.keywords = _split_keywords(props.keywords.strip())
            fallback_created = props.created
            fallback_modified = props.modified

        blocks: list[str] = []
        first_heading = ""
        for para in document.paragraphs:
            txt = para.text.strip()
            if not txt:
                continue
            if not first_heading and para.style and "heading" in (para.style.name or "").lower():
                first_heading = txt[:500]
            blocks.append(txt)

        for table in document.tables:
            for row in table.rows:
                cells = [
                    cell.text.strip().replace("\n", " ") for cell in row.cells if cell.text.strip()
                ]
                if cells:
                    blocks.append(" | ".join(cells))
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            400,
            "INVALID_DOCX",
            f"DOCX 正文或属性解析失败：{exc}",
        ) from exc

    doc.full_text = "\n\n".join(blocks)
    if not doc.title and first_heading:
        doc.title = first_heading

    if doc.full_text:
        _extract_heuristics(doc.full_text, doc)

    # Prefer explicit year in document text/title over template file properties (Low-01)
    if doc.year is None and doc.title:
        m_title_yr = YEAR_RE.search(doc.title)
        if m_title_yr:
            yr = int(m_title_yr.group(1))
            if 1900 <= yr <= 2100:
                doc.year = yr

    if doc.year is None:
        for dt in (fallback_modified, fallback_created):
            if (
                dt is not None
                and not _is_default_docx_template_timestamp(dt)
                and 1900 <= dt.year <= 2100
            ):
                doc.year = dt.year
                break

    if not doc.title and fallback_filename:
        doc.title = Path(fallback_filename).stem
    return _scrub_document_surrogates(doc)
