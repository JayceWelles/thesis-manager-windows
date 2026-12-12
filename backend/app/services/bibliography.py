"""Pure-Python academic bibliography parsers (RIS, BibTeX, EndNote .enw, NoteExpress .net, CSL-JSON)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.core.exceptions import AppError
from app.core.input_safety import json_contains_lone_surrogate

YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")

RIS_TYPE_MAP = {
    "JOUR": "journal_article",
    "EJOUR": "journal_article",
    "THES": "thesis",
    "BOOK": "book",
    "CHAP": "book",
    "CONF": "conference",
    "CPAPER": "conference",
    "RPRT": "report",
    "ELEC": "webpage",
    "WEB": "webpage",
    "STAT": "policy_doc",
    "GOVDOC": "policy_doc",
    "CASE": "case_archive",
}

BIBTEX_TYPE_MAP = {
    "article": "journal_article",
    "phdthesis": "thesis",
    "mastersthesis": "thesis",
    "book": "book",
    "inbook": "book",
    "incollection": "book",
    "inproceedings": "conference",
    "conference": "conference",
    "techreport": "report",
    "online": "webpage",
    "electronic": "webpage",
    "misc": "other",
}

ENDNOTE_TYPE_MAP = {
    "journal article": "journal_article",
    "thesis": "thesis",
    "book": "book",
    "book section": "book",
    "conference proceedings": "conference",
    "conference paper": "conference",
    "report": "report",
    "web page": "webpage",
    "electronic article": "journal_article",
    "government document": "policy_doc",
    "statute": "policy_doc",
}

CSL_TO_ITEM_TYPE = {
    "article-journal": "journal_article",
    "thesis": "thesis",
    "book": "book",
    "chapter": "book",
    "paper-conference": "conference",
    "report": "report",
    "webpage": "webpage",
    "post-weblog": "webpage",
    "legislation": "policy_doc",
    "interview": "interview",
    "legal_case": "case_archive",
}

ITEM_TO_CSL_TYPE = {
    "journal_article": "article-journal",
    "thesis": "thesis",
    "book": "book",
    "conference": "paper-conference",
    "report": "report",
    "webpage": "webpage",
    "policy_doc": "legislation",
    "interview": "interview",
    "case_archive": "legal_case",
    "other": "document",
}


@dataclass
class BibRecord:
    item_type: str = "journal_article"
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    journal_or_venue: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    publisher: str = ""
    doi: str = ""
    isbn: str = ""
    url: str = ""
    accessed_date: str = ""
    abstract: str = ""
    keywords: list[str] = field(default_factory=list)
    language: str = "zh"


def _extract_year(val: str | int | None) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if 1900 <= val <= 2100 else None
    m = YEAR_RE.search(str(val))
    return int(m.group(1)) if m else None


def _detect_lang(title: str, abstract: str = "") -> str:
    sample = f"{title} {abstract}"
    return "zh" if re.search(r"[\u4e00-\u9fff]", sample) else "en"


def decode_text_bytes(raw: bytes) -> str:
    """Decode UTF-8 / UTF-8-SIG / GB18030 (common for CNKI exports) safely."""
    if b"\x00" in raw[:4096]:
        raise AppError(400, "INVALID_BIBLIOGRAPHY_FILE", "题录文件疑似二进制文件，无法解析")
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def detect_bib_format(text: str, filename: str = "") -> str:
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "ris":
        return "ris"
    if ext == "bib":
        return "bibtex"
    if ext == "enw":
        return "endnote"
    if ext == "net":
        return "noteexpress"
    if ext == "json":
        return "csl_json"

    stripped = text.lstrip()
    if stripped.startswith(("[", "{")) and ('"title"' in stripped or '"type"' in stripped):
        return "csl_json"
    if re.search(r"^TY\s{1,2}-\s*", stripped, re.M):
        return "ris"
    if re.search(r"^@\w+\s*[{(]", stripped, re.M):
        return "bibtex"
    if re.search(r"^%0\s+", stripped, re.M):
        return "endnote"
    if re.search(r"^\{Reference Type\}:", stripped, re.M | re.I):
        return "noteexpress"
    raise AppError(400, "UNSUPPORTED_BIB_FORMAT", "无法识别题录格式（支持 RIS / BibTeX / EndNote .enw / NoteExpress .net / CSL-JSON）")


def parse_ris(text: str) -> list[BibRecord]:
    records: list[BibRecord] = []
    cur: BibRecord | None = None
    start_page = ""
    end_page = ""
    last_tag = ""

    for line in text.splitlines():
        m = re.match(r"^([A-Z0-9]{2})\s{1,2}-\s?(.*)$", line)
        if m:
            tag, val = m.group(1), m.group(2).strip()
            last_tag = tag
            if tag == "TY":
                cur = BibRecord(item_type=RIS_TYPE_MAP.get(val.upper(), "journal_article"))
                start_page = ""
                end_page = ""
            elif tag == "ER":
                if cur and cur.title:
                    if start_page and not cur.pages:
                        cur.pages = f"{start_page}-{end_page}" if end_page else start_page
                    cur.language = _detect_lang(cur.title, cur.abstract)
                    records.append(cur)
                cur = None
            elif cur is not None:
                if tag in ("TI", "T1") and not cur.title:
                    cur.title = val
                elif tag in ("AU", "A1"):
                    if val:
                        cur.authors.append(val)
                elif tag in ("PY", "Y1") and cur.year is None:
                    cur.year = _extract_year(val)
                elif tag in ("JO", "JF", "T2", "JA") and not cur.journal_or_venue:
                    cur.journal_or_venue = val
                elif tag == "VL":
                    cur.volume = val
                elif tag == "IS":
                    cur.issue = val
                elif tag == "SP":
                    start_page = val
                elif tag == "EP":
                    end_page = val
                elif tag == "PB":
                    cur.publisher = val
                elif tag == "DO":
                    cur.doi = val
                elif tag == "SN":
                    cur.isbn = val
                elif tag == "UR":
                    cur.url = val
                elif tag in ("AB", "N2"):
                    cur.abstract = (cur.abstract + " " + val).strip() if cur.abstract else val
                elif tag == "KW":
                    for kw in re.split(r"[;；,，]", val):
                        if kw.strip():
                            cur.keywords.append(kw.strip())
                elif tag == "Y2" and not cur.accessed_date:
                    cur.accessed_date = val[:32]
        elif cur is not None and line.strip() and last_tag in ("AB", "N2", "TI", "T1"):
            cont = line.strip()
            if last_tag in ("AB", "N2"):
                cur.abstract = (cur.abstract + " " + cont).strip()
            else:
                cur.title = (cur.title + " " + cont).strip()

    if cur and cur.title:
        if start_page and not cur.pages:
            cur.pages = f"{start_page}-{end_page}" if end_page else start_page
        cur.language = _detect_lang(cur.title, cur.abstract)
        records.append(cur)
    return records


def _clean_bibtex_value(val: str) -> str:
    val = val.strip()
    if (val.startswith("{") and val.endswith("}")) or (val.startswith('"') and val.endswith('"')):
        val = val[1:-1]
    val = val.replace("{", "").replace("}", "")
    val = val.replace(r"\&", "&").replace(r"\%", "%").replace(r"\_", "_")
    return re.sub(r"\s+", " ", val).strip()


def parse_bibtex(text: str) -> list[BibRecord]:
    records: list[BibRecord] = []
    idx = 0
    n = len(text)
    while idx < n:
        at_pos = text.find("@", idx)
        if at_pos == -1:
            break
        m = re.match(r"@(\w+)\s*([{(])", text[at_pos:])
        if not m:
            idx = at_pos + 1
            continue
        entry_type = m.group(1).lower()
        open_ch = m.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        body_start = at_pos + m.end()
        depth = 1
        pos = body_start
        while pos < n and depth > 0:
            ch = text[pos]
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
            pos += 1
        body = text[body_start : pos - 1]
        idx = pos
        if entry_type in ("comment", "preamble", "string"):
            continue

        comma_pos = body.find(",")
        if comma_pos == -1:
            continue
        fields_str = body[comma_pos + 1 :]
        fields: dict[str, str] = {}

        fpos = 0
        fn = len(fields_str)
        while fpos < fn:
            while fpos < fn and fields_str[fpos] in " \t\r\n,":
                fpos += 1
            if fpos >= fn:
                break
            eq = fields_str.find("=", fpos)
            if eq == -1:
                break
            key = fields_str[fpos:eq].strip().lower()
            vpos = eq + 1
            while vpos < fn and fields_str[vpos] in " \t\r\n":
                vpos += 1
            if vpos >= fn:
                break
            if fields_str[vpos] == "{":
                vdepth = 1
                vend = vpos + 1
                while vend < fn and vdepth > 0:
                    if fields_str[vend] == "{":
                        vdepth += 1
                    elif fields_str[vend] == "}":
                        vdepth -= 1
                    vend += 1
                raw_val = fields_str[vpos:vend]
                fpos = vend
            elif fields_str[vpos] == '"':
                vend = vpos + 1
                while vend < fn:
                    if fields_str[vend] == '"' and fields_str[vend - 1] != "\\":
                        vend += 1
                        break
                    vend += 1
                raw_val = fields_str[vpos:vend]
                fpos = vend
            else:
                vend = vpos
                while vend < fn and fields_str[vend] not in ",\r\n":
                    vend += 1
                raw_val = fields_str[vpos:vend]
                fpos = vend
            if key:
                fields[key] = _clean_bibtex_value(raw_val)

        title = fields.get("title", "")
        if not title:
            continue
        authors_raw = fields.get("author", "")
        authors = [a.strip() for a in re.split(r"\s+and\s+|[;；]", authors_raw) if a.strip()]
        kw_raw = fields.get("keywords", "")
        keywords = [k.strip() for k in re.split(r"[;；,，]", kw_raw) if k.strip()]

        rec = BibRecord(
            item_type=BIBTEX_TYPE_MAP.get(entry_type, "other"),
            title=title,
            authors=authors,
            year=_extract_year(fields.get("year")),
            journal_or_venue=fields.get("journal") or fields.get("booktitle") or fields.get("school", ""),
            volume=fields.get("volume", ""),
            issue=fields.get("number", ""),
            pages=fields.get("pages", "").replace("--", "-"),
            publisher=fields.get("publisher", ""),
            doi=fields.get("doi", ""),
            isbn=fields.get("isbn") or fields.get("issn", ""),
            url=fields.get("url", ""),
            abstract=fields.get("abstract", ""),
            keywords=keywords,
            language=_detect_lang(title, fields.get("abstract", "")),
        )
        records.append(rec)
    return records


def parse_endnote(text: str) -> list[BibRecord]:
    records: list[BibRecord] = []
    cur: BibRecord | None = None
    for line in text.splitlines():
        if not line.strip():
            if cur and cur.title:
                cur.language = _detect_lang(cur.title, cur.abstract)
                records.append(cur)
                cur = None
            continue
        m = re.match(r"^%([A-Za-z0-9@])\s+(.*)$", line)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "0":
            if cur and cur.title:
                cur.language = _detect_lang(cur.title, cur.abstract)
                records.append(cur)
            cur = BibRecord(item_type=ENDNOTE_TYPE_MAP.get(val.lower(), "journal_article"))
            continue
        if cur is None:
            cur = BibRecord()
        if tag == "T":
            cur.title = val
        elif tag == "A":
            cur.authors.append(val)
        elif tag == "D":
            cur.year = _extract_year(val)
        elif tag in ("J", "B") and not cur.journal_or_venue:
            cur.journal_or_venue = val
        elif tag == "V":
            cur.volume = val
        elif tag == "N":
            cur.issue = val
        elif tag == "P":
            cur.pages = val
        elif tag == "I":
            cur.publisher = val
        elif tag == "R":
            cur.doi = val
        elif tag == "@":
            cur.isbn = val
        elif tag == "U":
            cur.url = val
        elif tag == "X":
            cur.abstract = (cur.abstract + " " + val).strip()
        elif tag == "K":
            for kw in re.split(r"[;；,，\n]", val):
                if kw.strip():
                    cur.keywords.append(kw.strip())

    if cur and cur.title:
        cur.language = _detect_lang(cur.title, cur.abstract)
        records.append(cur)
    return records


def parse_noteexpress(text: str) -> list[BibRecord]:
    records: list[BibRecord] = []
    cur: BibRecord | None = None
    for line in text.splitlines():
        m = re.match(r"^\{([^}]+)\}:\s*(.*)$", line.strip())
        if not m:
            continue
        key, val = m.group(1).strip().lower(), m.group(2).strip()
        if key == "reference type":
            if cur and cur.title:
                cur.language = _detect_lang(cur.title, cur.abstract)
                records.append(cur)
            cur = BibRecord(item_type=ENDNOTE_TYPE_MAP.get(val.lower(), "journal_article"))
            continue
        if cur is None:
            cur = BibRecord()
        if key == "title":
            cur.title = val
        elif key == "author":
            for a in re.split(r"[;；]", val):
                if a.strip():
                    cur.authors.append(a.strip())
        elif key == "year":
            cur.year = _extract_year(val)
        elif key in ("journal", "periodical", "book title"):
            cur.journal_or_venue = val
        elif key == "volume":
            cur.volume = val
        elif key == "issue":
            cur.issue = val
        elif key == "pages":
            cur.pages = val
        elif key == "publisher":
            cur.publisher = val
        elif key == "doi":
            cur.doi = val
        elif key in ("isbn", "issn"):
            cur.isbn = val
        elif key == "url":
            cur.url = val
        elif key == "abstract":
            cur.abstract = val
        elif key == "keywords":
            for kw in re.split(r"[;；,，]", val):
                if kw.strip():
                    cur.keywords.append(kw.strip())

    if cur and cur.title:
        cur.language = _detect_lang(cur.title, cur.abstract)
        records.append(cur)
    return records


def _csl_scalar_str(item: dict[str, Any], *keys: str, allow_int: bool = False) -> str:
    for key in keys:
        if key not in item or item[key] is None:
            continue
        val = item[key]
        if isinstance(val, str):
            return val.strip()
        if allow_int and isinstance(val, int) and not isinstance(val, bool):
            return str(val)
        raise AppError(400, "INVALID_CSL_JSON", f"CSL-JSON 字段 '{key}' 类型无效")
    return ""


def _parse_csl_author_entry(entry: Any) -> str:
    if isinstance(entry, dict):
        lit_val = entry.get("literal")
        if lit_val is not None:
            if not isinstance(lit_val, str):
                raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON 作者 literal 字段必须为字符串")
            return lit_val.strip()
        fam_val = entry.get("family")
        giv_val = entry.get("given")
        if (fam_val is not None and not isinstance(fam_val, str)) or (
            giv_val is not None and not isinstance(giv_val, str)
        ):
            raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON 作者 family/given 字段必须为字符串")
        family = (fam_val or "").strip()
        given = (giv_val or "").strip()
        if not family and not given:
            return ""
        if re.search(r"[\u4e00-\u9fff]", family + given):
            return f"{family}{given}".strip()
        return f"{family}, {given}".strip(", ")
    if isinstance(entry, str):
        return entry.strip()
    raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON author 列表元素必须为作者对象或字符串")


def _normalize_date_str(raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    m_ymd = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:\b|T|\s|$)", s)
    if not m_ymd:
        m_ymd = re.match(r"^(\d{4})年(\d{1,2})月(\d{1,2})日?", s)
    if m_ymd:
        y, mo, d = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        if 1 <= y <= 9999 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    m_ym = re.match(r"^(\d{4})[-/.](\d{1,2})(?:\b|\s|$)", s)
    if m_ym:
        y, mo = int(m_ym.group(1)), int(m_ym.group(2))
        if 1 <= y <= 9999 and 1 <= mo <= 12:
            return f"{y:04d}-{mo:02d}"
    return s[:32]


def _parse_csl_int_date_part(val: Any, field_label: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, str)):
        raise AppError(400, "INVALID_CSL_JSON", f"CSL-JSON {field_label} 日期格式无效")
    if isinstance(val, str):
        stripped = val.strip()
        if not (stripped.isascii() and stripped.isdecimal() and 1 <= len(stripped) <= 8):
            raise AppError(400, "INVALID_CSL_JSON", f"CSL-JSON {field_label} 日期格式无效")
        try:
            return int(stripped)
        except ValueError as exc:
            raise AppError(400, "INVALID_CSL_JSON", f"CSL-JSON {field_label} 日期格式无效") from exc
    return val


def _parse_csl_accessed(accessed: Any) -> str:
    if accessed is None:
        return ""
    if isinstance(accessed, str):
        return _normalize_date_str(accessed)
    if isinstance(accessed, dict):
        result = ""
        parts = accessed.get("date-parts")
        if parts is not None:
            if not isinstance(parts, list):
                raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON accessed.date-parts 必须为数组")
            if parts:
                first = parts[0]
                if not isinstance(first, list):
                    raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON accessed.date-parts 条目必须为数组")
                if first:
                    nums = [_parse_csl_int_date_part(p, "accessed.date-parts") for p in first[:3]]
                    year = nums[0]
                    if not (1 <= year <= 9999):
                        raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON accessed.date-parts 年份超出有效范围")
                    if len(nums) >= 3:
                        mo, day = nums[1], nums[2]
                        if not (1 <= mo <= 12 and 1 <= day <= 31):
                            raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON accessed.date-parts 月/日超出有效范围")
                        result = f"{year:04d}-{mo:02d}-{day:02d}"
                    elif len(nums) == 2:
                        mo = nums[1]
                        if not (1 <= mo <= 12):
                            raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON accessed.date-parts 月份超出有效范围")
                        result = f"{year:04d}-{mo:02d}"
                    else:
                        result = f"{year:04d}"
        if accessed.get("raw") is not None:
            raw_val = accessed["raw"]
            if not isinstance(raw_val, (str, int)) or isinstance(raw_val, bool):
                raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON accessed.raw 格式无效")
            if not result:
                result = _normalize_date_str(str(raw_val))
        if accessed.get("literal") is not None:
            lit_val = accessed["literal"]
            if not isinstance(lit_val, (str, int)) or isinstance(lit_val, bool):
                raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON accessed.literal 格式无效")
            if not result:
                result = _normalize_date_str(str(lit_val))
        return result
    raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON accessed 字段类型无效")


def _reject_non_finite_json_constant(token: str) -> None:
    raise ValueError(f"不允许非标准 JSON 数值常量：{token}")


def parse_csl_json(text: str) -> list[BibRecord]:
    try:
        parsed = json.loads(text, parse_constant=_reject_non_finite_json_constant)
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise AppError(400, "INVALID_CSL_JSON", f"CSL-JSON 解析失败：{exc}") from exc

    # Reaudit4 M-03: json.loads decodes "\\ud800"-style escapes into lone UTF-16 surrogates that
    # cannot be stored as UTF-8 (sqlite3 UnicodeEncodeError -> 500) nor serialized in responses.
    if json_contains_lone_surrogate(parsed):
        raise AppError(
            400,
            "INVALID_CSL_JSON",
            "CSL-JSON 解析失败：包含非法的孤立 UTF-16 代理字符（\\uD800-\\uDFFF）",
        )

    if isinstance(parsed, dict):
        items: list[Any] = [parsed]
    elif isinstance(parsed, list):
        items = parsed
    else:
        raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON 根节点必须为对象或对象数组")

    records: list[BibRecord] = []
    for item in items:
        if not isinstance(item, dict):
            raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON 条目必须为 JSON 对象")

        title = _csl_scalar_str(item, "title")
        if not title:
            continue

        authors: list[str] = []
        raw_author = item.get("author")
        if raw_author is None:
            author_entries: list[Any] = []
        elif isinstance(raw_author, list):
            author_entries = raw_author
        elif isinstance(raw_author, (dict, str)):
            author_entries = [raw_author]
        else:
            raise AppError(
                400,
                "INVALID_CSL_JSON",
                "CSL-JSON 的 author 字段必须为作者数组、单个作者对象或字符串",
            )
        for entry in author_entries:
            name = _parse_csl_author_entry(entry)
            if name:
                authors.append(name)

        year = None
        issued = item.get("issued")
        if issued is not None:
            if isinstance(issued, dict):
                parts = issued.get("date-parts")
                if parts is not None:
                    if not isinstance(parts, list):
                        raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON issued.date-parts 必须为数组")
                    if parts and isinstance(parts[0], list) and parts[0]:
                        first_part = parts[0][0]
                        if not isinstance(first_part, (str, int)) or isinstance(first_part, bool):
                            raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON issued.date-parts 年份格式无效")
                        year = _extract_year(first_part)
                if issued.get("raw") is not None:
                    raw_issued = issued["raw"]
                    if not isinstance(raw_issued, (str, int)) or isinstance(raw_issued, bool):
                        raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON issued.raw 格式无效")
                    if year is None:
                        year = _extract_year(raw_issued)
                if issued.get("literal") is not None:
                    lit_issued = issued["literal"]
                    if not isinstance(lit_issued, (str, int)) or isinstance(lit_issued, bool):
                        raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON issued.literal 格式无效")
                    if year is None:
                        year = _extract_year(lit_issued)
            elif isinstance(issued, (str, int)) and not isinstance(issued, bool):
                year = _extract_year(issued)
            else:
                raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON issued 字段类型无效")

        accessed_date = _parse_csl_accessed(item.get("accessed"))

        kw_val = item["keyword"] if "keyword" in item else item.get("keywords")
        if kw_val is None:
            keywords: list[str] = []
        elif isinstance(kw_val, str):
            keywords = [k.strip() for k in re.split(r"[;；,，]", kw_val) if k.strip()]
        elif isinstance(kw_val, list):
            keywords = []
            for k in kw_val:
                if not isinstance(k, str):
                    raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON keywords 列表元素必须为字符串")
                if k.strip():
                    keywords.append(k.strip())
        else:
            raise AppError(400, "INVALID_CSL_JSON", "CSL-JSON keyword/keywords 必须为字符串或字符串数组")

        abstract = _csl_scalar_str(item, "abstract")
        csl_type = _csl_scalar_str(item, "type").lower()
        language = _csl_scalar_str(item, "language") or _detect_lang(title, abstract)

        rec = BibRecord(
            item_type=CSL_TO_ITEM_TYPE.get(csl_type, "other"),
            title=title,
            authors=authors,
            year=year,
            journal_or_venue=_csl_scalar_str(item, "container-title"),
            volume=_csl_scalar_str(item, "volume", allow_int=True),
            issue=_csl_scalar_str(item, "issue", allow_int=True),
            pages=_csl_scalar_str(item, "page", allow_int=True),
            publisher=_csl_scalar_str(item, "publisher"),
            doi=_csl_scalar_str(item, "DOI", "doi"),
            isbn=_csl_scalar_str(item, "ISBN", "ISSN"),
            url=_csl_scalar_str(item, "URL", "url"),
            accessed_date=accessed_date,
            abstract=abstract,
            keywords=keywords,
            language=language,
        )
        records.append(rec)
    return records


def parse_bibliography(text: str, fmt: str = "auto", filename: str = "") -> tuple[str, list[BibRecord]]:
    resolved_fmt = detect_bib_format(text, filename) if fmt in ("", "auto") else fmt.lower()
    if resolved_fmt == "ris":
        return resolved_fmt, parse_ris(text)
    if resolved_fmt in ("bib", "bibtex"):
        return "bibtex", parse_bibtex(text)
    if resolved_fmt in ("enw", "endnote"):
        return "endnote", parse_endnote(text)
    if resolved_fmt in ("net", "noteexpress"):
        return "noteexpress", parse_noteexpress(text)
    if resolved_fmt in ("json", "csl", "csl_json", "csl-json"):
        return "csl_json", parse_csl_json(text)
    raise AppError(400, "UNSUPPORTED_BIB_FORMAT", f"不支持的题录格式：{fmt}")


def build_csl_json(
    *,
    lit_id: str,
    item_type: str,
    title: str,
    authors: list[str],
    year: int | None,
    journal_or_venue: str = "",
    volume: str = "",
    issue: str = "",
    pages: str = "",
    publisher: str = "",
    doi: str = "",
    isbn: str = "",
    url: str = "",
    accessed_date: str = "",
    language: str = "zh",
) -> dict[str, Any]:
    """Generate standardized CSL-JSON structure for downstream GB/T 7714 CSL rendering."""
    csl_authors: list[dict[str, str]] = []
    for a in authors:
        a = a.strip()
        if not a:
            continue
        if re.search(r"[\u4e00-\u9fff]", a):
            csl_authors.append({"literal": a})
        elif "," in a:
            fam, giv = [p.strip() for p in a.split(",", 1)]
            csl_authors.append({"family": fam, "given": giv})
        else:
            parts = a.split()
            if len(parts) >= 2:
                csl_authors.append({"family": parts[-1], "given": " ".join(parts[:-1])})
            else:
                csl_authors.append({"literal": a})

    csl: dict[str, Any] = {
        "id": lit_id,
        "type": ITEM_TO_CSL_TYPE.get(item_type, "document"),
        "title": title,
        "author": csl_authors,
        "language": language,
    }
    if year:
        csl["issued"] = {"date-parts": [[year]]}
    if journal_or_venue:
        csl["container-title"] = journal_or_venue
    if volume:
        csl["volume"] = volume
    if issue:
        csl["issue"] = issue
    if pages:
        csl["page"] = pages
    if publisher:
        csl["publisher"] = publisher
    if doi:
        csl["DOI"] = doi
    if isbn:
        csl["ISBN"] = isbn
    if url:
        csl["URL"] = url
    if accessed_date:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", accessed_date)
        if m:
            csl["accessed"] = {"date-parts": [[int(m.group(1)), int(m.group(2)), int(m.group(3))]]}
    return csl
