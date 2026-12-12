"""Schemas for full-text search results."""

from __future__ import annotations

from pydantic import BaseModel


class SearchHitResponse(BaseModel):
    literature_id: str
    item_type: str
    title: str
    title_highlight: str
    authors: list[str]
    year: int | None
    journal_or_venue: str
    reading_status: str
    score: float
    matched_by: str
    snippet: str
    version: int


class SearchResponse(BaseModel):
    query: str
    total: int
    items: list[SearchHitResponse]
