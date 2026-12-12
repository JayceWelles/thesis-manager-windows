"""Two-level duplicate literature detection: Level 1 SHA-256 exact + Level 2 DOI/title+author+year fuzzy."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.input_safety import replace_surrogates
from app.models.entities import FileAsset, Literature, LiteratureFile

PUNCT_SPACE_RE = re.compile(r"[\s\-_—:：,，.。;；!！?？'\"“”‘’()（）\[\]【】《》<>]+")


def _normalize_text(value: str) -> str:
    # Reaudit4 M-03 (fix5-resume) defense in depth: derived *_norm columns must always be
    # UTF-8 encodable. Lone surrogates (U+D800..U+DFFF) from any entry point that bypassed the
    # request-schema guard (imports / parsers / legacy rows) are replaced with U+FFFD so they can
    # never crash the SQLite UPDATE with UnicodeEncodeError (500).
    return PUNCT_SPACE_RE.sub("", replace_surrogates(value or "").strip().lower())


def normalize_title(title: str) -> str:
    return _normalize_text(title)


def normalize_author(author: str) -> str:
    return _normalize_text(author)


def normalize_doi(doi: str) -> str:
    val = (doi or "").strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if val.startswith(prefix):
            val = val[len(prefix) :]
    return val.strip()


@dataclass
class DuplicateCandidate:
    literature_id: str
    title: str
    authors: list[str]
    year: int | None
    doi: str
    match_level: str  # "exact_sha256" | "fuzzy_doi" | "fuzzy_metadata"
    similarity: float


def find_duplicates(
    db: Session,
    *,
    sha256: str | None = None,
    doi: str = "",
    title: str = "",
    authors: list[str] | None = None,
    year: int | None = None,
    exclude_literature_id: str | None = None,
) -> list[DuplicateCandidate]:
    """Run two-level deduplication returning matched candidates ordered by confidence."""
    candidates: dict[str, DuplicateCandidate] = {}

    # Level 1: Exact binary SHA-256 match
    if sha256:
        stmt = (
            select(Literature)
            .join(LiteratureFile, LiteratureFile.literature_id == Literature.id)
            .join(FileAsset, FileAsset.id == LiteratureFile.file_asset_id)
            .where(FileAsset.sha256 == sha256)
        )
        for lit in db.execute(stmt).scalars().all():
            if lit.id == exclude_literature_id:
                continue
            candidates[lit.id] = DuplicateCandidate(
                literature_id=lit.id,
                title=lit.title,
                authors=list(lit.authors or []),
                year=lit.year,
                doi=lit.doi,
                match_level="exact_sha256",
                similarity=1.0,
            )

    # Level 2a: Normalized DOI exact match
    norm_doi = normalize_doi(doi)
    if norm_doi:
        stmt = select(Literature).where(Literature.doi != "")
        for lit in db.execute(stmt).scalars().all():
            if lit.id == exclude_literature_id or lit.id in candidates:
                continue
            if normalize_doi(lit.doi) == norm_doi:
                candidates[lit.id] = DuplicateCandidate(
                    literature_id=lit.id,
                    title=lit.title,
                    authors=list(lit.authors or []),
                    year=lit.year,
                    doi=lit.doi,
                    match_level="fuzzy_doi",
                    similarity=1.0,
                )

    # Level 2b: Title + first author + year fuzzy similarity
    norm_title = normalize_title(title)
    first_author = normalize_author(authors[0]) if authors else ""
    if len(norm_title) >= 4:
        stmt = select(Literature)
        for lit in db.execute(stmt).scalars().all():
            if lit.id == exclude_literature_id or lit.id in candidates:
                continue
            other_title = lit.title_norm or normalize_title(lit.title)
            if not other_title:
                continue
            title_ratio = difflib.SequenceMatcher(None, norm_title, other_title).ratio()
            if title_ratio < 0.85:
                continue

            other_author = lit.first_author_norm or (
                normalize_author(lit.authors[0]) if lit.authors else ""
            )
            author_ok = True
            if first_author and other_author:
                author_ratio = difflib.SequenceMatcher(None, first_author, other_author).ratio()
                author_ok = (
                    author_ratio >= 0.75
                    or first_author in other_author
                    or other_author in first_author
                )

            year_ok = True
            if year is not None and lit.year is not None:
                year_ok = abs(year - lit.year) <= 1

            # Very high title match (>= 0.94) or strong title + matching author & year
            if (title_ratio >= 0.94 and year_ok) or (author_ok and year_ok):
                candidates[lit.id] = DuplicateCandidate(
                    literature_id=lit.id,
                    title=lit.title,
                    authors=list(lit.authors or []),
                    year=lit.year,
                    doi=lit.doi,
                    match_level="fuzzy_metadata",
                    similarity=round(title_ratio, 4),
                )

    return sorted(
        candidates.values(),
        key=lambda c: (0 if c.match_level == "exact_sha256" else 1, -c.similarity),
    )
