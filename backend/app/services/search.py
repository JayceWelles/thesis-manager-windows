"""Chinese + English full-text search using jieba search-mode FTS5 shadow index + trigram fallback."""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass

import jieba
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.entities import Literature, LiteratureCollection, LiteratureNote, LiteratureTag

# Silence verbose jieba startup logs
jieba.setLogLevel(logging.WARNING)
logger = logging.getLogger("thesis_manager.search")

TOKEN_KEEP_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]+")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
WHITESPACE_RE = re.compile(r"\s+")


def segment_for_fts(raw_text: str) -> str:
    """Segment Chinese/English text with jieba search-engine mode + CJK bigrams for 2-char recall."""
    if not raw_text:
        return ""
    tokens: list[str] = []
    for tok in jieba.cut_for_search(raw_text):
        tok = tok.strip().lower()
        if not tok:
            continue
        if TOKEN_KEEP_RE.search(tok):
            tokens.append(tok)

    # Supplement with adjacent CJK bigrams so 2-char domain terms (e.g., 临江, 数字, 涉企)
    # inside compound strings are always retrievable even if jieba splits across boundaries.
    for run in CJK_RUN_RE.findall(raw_text):
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])
    return " ".join(tokens)


def sync_literature_fts(db: Session, literature_id: str) -> None:
    """Upsert both jieba shadow FTS5 row and trigram fallback FTS5 row for a literature item."""
    lit = db.get(Literature, literature_id)
    if lit is None:
        delete_literature_fts(db, literature_id)
        return

    notes_rows = db.execute(
        select(LiteratureNote.title, LiteratureNote.content).where(
            LiteratureNote.literature_id == literature_id
        )
    ).all()
    notes_raw = "\n".join(f"{t or ''} {c or ''}".strip() for t, c in notes_rows if t or c)

    authors_raw = " ".join(str(a) for a in (lit.authors or []))
    keywords_raw = " ".join(str(k) for k in (lit.keywords or []))
    full_text_raw = lit.full_text or lit.snapshot_md or ""

    # Delete existing index rows first (FTS5 virtual tables don't enforce PK uniqueness)
    delete_literature_fts(db, literature_id)

    db.execute(
        text(
            """
            INSERT INTO literature_fts_jieba (
                literature_id, title_seg, authors_seg, abstract_seg,
                keywords_seg, full_text_seg, notes_seg
            ) VALUES (
                :lit_id, :title_seg, :authors_seg, :abstract_seg,
                :keywords_seg, :full_text_seg, :notes_seg
            )
            """
        ),
        {
            "lit_id": literature_id,
            "title_seg": segment_for_fts(lit.title or ""),
            "authors_seg": segment_for_fts(authors_raw),
            "abstract_seg": segment_for_fts(lit.abstract or ""),
            "keywords_seg": segment_for_fts(keywords_raw),
            "full_text_seg": segment_for_fts(full_text_raw),
            "notes_seg": segment_for_fts(notes_raw),
        },
    )

    db.execute(
        text(
            """
            INSERT INTO literature_fts_trigram (
                literature_id, title_raw, authors_raw, abstract_raw, full_text_raw, notes_raw
            ) VALUES (
                :lit_id, :title_raw, :authors_raw, :abstract_raw, :full_text_raw, :notes_raw
            )
            """
        ),
        {
            "lit_id": literature_id,
            "title_raw": lit.title or "",
            "authors_raw": authors_raw,
            "abstract_raw": lit.abstract or "",
            "full_text_raw": full_text_raw,
            "notes_raw": notes_raw,
        },
    )


def delete_literature_fts(db: Session, literature_id: str) -> None:
    db.execute(
        text("DELETE FROM literature_fts_jieba WHERE literature_id = :lit_id"),
        {"lit_id": literature_id},
    )
    db.execute(
        text("DELETE FROM literature_fts_trigram WHERE literature_id = :lit_id"),
        {"lit_id": literature_id},
    )


def _quote_fts_token(tok: str) -> str:
    safe = tok.replace('"', '""')
    return f'"{safe}"'


def _build_jieba_match_expr(query: str) -> tuple[str, list[str]]:
    """Convert user search string into safe FTS5 MATCH expression and highlight terms."""
    parts = [p.strip() for p in WHITESPACE_RE.split(query.strip()) if p.strip()]
    if not parts:
        return "", []

    highlight_terms: list[str] = []
    and_clauses: list[str] = []
    for part in parts:
        highlight_terms.append(part)
        segs = [
            t.strip().lower()
            for t in jieba.cut_for_search(part)
            if t.strip() and TOKEN_KEEP_RE.search(t)
        ]
        # Deduplicate while preserving order
        seen: set[str] = set()
        uniq_segs: list[str] = []
        for s in segs:
            if s not in seen:
                seen.add(s)
                uniq_segs.append(s)
                if s not in highlight_terms:
                    highlight_terms.append(s)
        if not uniq_segs:
            continue
        if len(uniq_segs) == 1:
            and_clauses.append(_quote_fts_token(uniq_segs[0]))
        else:
            # Prefer exact phrase or all constituent tokens (OR full-part token when indexed)
            part_lower = part.lower()
            if part_lower in seen:
                and_clauses.append(_quote_fts_token(part_lower))
            else:
                sub_expr = " AND ".join(_quote_fts_token(s) for s in uniq_segs)
                and_clauses.append(f"({sub_expr})")

    return " AND ".join(and_clauses), sorted(set(highlight_terms), key=len, reverse=True)


def make_highlighted_snippet(
    text_source: str,
    terms: list[str],
    window: int = 120,
) -> str:
    """Produce an XSS-safe HTML snippet with <mark>...</mark> around matched terms."""
    if not text_source:
        return ""
    compact = WHITESPACE_RE.sub(" ", text_source).strip()
    if not compact:
        return ""

    valid_terms = [t for t in terms if t]
    if not valid_terms:
        return html.escape(compact[: window * 2])

    pattern = re.compile("|".join(re.escape(t) for t in valid_terms), re.I)
    m = pattern.search(compact)
    if m:
        start = max(0, m.start() - window // 2)
        end = min(len(compact), m.end() + window)
        excerpt = compact[start:end]
        prefix = "…" if start > 0 else ""
        suffix = "…" if end < len(compact) else ""
    else:
        excerpt = compact[: window * 2]
        prefix = ""
        suffix = "…" if len(compact) > window * 2 else ""

    # Escape raw text FIRST, then wrap matches safely
    out_parts: list[str] = [prefix]
    last_idx = 0
    for match in pattern.finditer(excerpt):
        out_parts.append(html.escape(excerpt[last_idx : match.start()]))
        out_parts.append(f"<mark>{html.escape(match.group(0))}</mark>")
        last_idx = match.end()
    out_parts.append(html.escape(excerpt[last_idx:]))
    out_parts.append(suffix)
    return "".join(out_parts)


def _bm25_to_positive_score(raw_rank: float | None) -> float:
    """Convert SQLite FTS5 bm25() (lower = better) to a strictly monotonic positive score."""
    r = float(raw_rank or 0.0)
    if r < 0.0:
        return round(1.0 - r, 4)
    return round(1.0 / (1.0 + r), 4)


@dataclass
class SearchHit:
    literature: Literature
    score: float
    matched_by: str  # "jieba_bm25" | "trigram_fallback"
    title_highlight: str
    snippet: str


def search_literature(
    db: Session,
    *,
    query: str,
    item_type: str | None = None,
    collection_id: str | None = None,
    tag_id: str | None = None,
    reading_status: str | None = None,
    year: int | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[SearchHit]]:
    """Run Chinese+English BM25 search via jieba FTS5 + trigram substring fallback."""
    q_clean = query.strip()
    if not q_clean:
        return 0, []

    match_expr, highlight_terms = _build_jieba_match_expr(q_clean)

    # Collect candidate scores: {lit_id: (score, matched_by)}
    scored: dict[str, tuple[float, str]] = {}

    # 1. Primary: jieba FTS5 BM25
    if match_expr:
        try:
            rows = db.execute(
                text(
                    """
                    SELECT literature_id,
                           bm25(literature_fts_jieba, 10.0, 5.0, 4.0, 5.0, 1.0, 3.0) AS rank
                    FROM literature_fts_jieba
                    WHERE literature_fts_jieba MATCH :expr
                    ORDER BY rank ASC
                    LIMIT 500
                    """
                ),
                {"expr": match_expr},
            ).all()
            for lit_id, rank in rows:
                score = _bm25_to_positive_score(rank)
                scored[str(lit_id)] = (score, "jieba_bm25")
        except Exception as exc:
            logger.debug("jieba FTS5 query skipped: %s", exc)

    # 2. Secondary fallback: FTS5 trigram for exact substrings (queries >= 3 chars)
    compact_q = WHITESPACE_RE.sub("", q_clean)
    if len(compact_q) >= 3:
        tri_expr = _quote_fts_token(q_clean)
        try:
            tri_rows = db.execute(
                text(
                    """
                    SELECT literature_id,
                           bm25(literature_fts_trigram, 8.0, 4.0, 3.0, 1.0, 2.0) AS rank
                    FROM literature_fts_trigram
                    WHERE literature_fts_trigram MATCH :expr
                    ORDER BY rank ASC
                    LIMIT 300
                    """
                ),
                {"expr": tri_expr},
            ).all()
            for lit_id, rank in tri_rows:
                sid = str(lit_id)
                tri_score = round(_bm25_to_positive_score(rank) * 0.6, 4)
                if sid not in scored:
                    scored[sid] = (tri_score, "trigram_fallback")
                else:
                    # Slight boost when both jieba and exact trigram match
                    prev_score, prev_by = scored[sid]
                    scored[sid] = (round(prev_score + 0.15, 4), prev_by)
        except Exception as exc:
            logger.debug("trigram FTS5 query skipped: %s", exc)

    if not scored:
        return 0, []

    # Load matching Literature records applying metadata filters
    stmt = select(Literature).where(Literature.id.in_(list(scored.keys())))
    if item_type:
        stmt = stmt.where(Literature.item_type == item_type)
    if reading_status:
        stmt = stmt.where(Literature.reading_status == reading_status)
    if year is not None:
        stmt = stmt.where(Literature.year == year)
    if collection_id:
        stmt = stmt.join(
            LiteratureCollection, LiteratureCollection.literature_id == Literature.id
        ).where(LiteratureCollection.collection_id == collection_id)
    if tag_id:
        stmt = stmt.join(LiteratureTag, LiteratureTag.literature_id == Literature.id).where(
            LiteratureTag.tag_id == tag_id
        )

    lits = db.execute(stmt).scalars().all()
    lits.sort(key=lambda lit: scored[lit.id][0], reverse=True)

    total = len(lits)
    page_lits = lits[offset : offset + limit]

    # Fetch notes for page items so snippets can show note hits too
    page_ids = [lit.id for lit in page_lits]
    notes_by_lit: dict[str, str] = {}
    if page_ids:
        note_rows = db.execute(
            select(LiteratureNote.literature_id, LiteratureNote.content).where(
                LiteratureNote.literature_id.in_(page_ids)
            )
        ).all()
        for lid, content in note_rows:
            notes_by_lit[lid] = (notes_by_lit.get(lid, "") + " " + (content or "")).strip()

    hits: list[SearchHit] = []
    for lit in page_lits:
        score, matched_by = scored[lit.id]
        title_hl = make_highlighted_snippet(lit.title, highlight_terms, window=200)
        # Pick best source text for snippet
        snippet_source = ""
        for candidate in (lit.abstract, lit.full_text, lit.snapshot_md, notes_by_lit.get(lit.id, ""), lit.title):
            if candidate and any(t.lower() in candidate.lower() for t in highlight_terms):
                snippet_source = candidate
                break
        if not snippet_source:
            snippet_source = lit.abstract or lit.full_text[:300] or lit.title
        snippet = make_highlighted_snippet(snippet_source, highlight_terms, window=140)
        hits.append(
            SearchHit(
                literature=lit,
                score=score,
                matched_by=matched_by,
                title_highlight=title_hl,
                snippet=snippet,
            )
        )

    return total, hits
