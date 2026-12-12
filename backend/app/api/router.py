"""Root /api/v1 router assembling all Phase 1 endpoint modules."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import (
    annotations,
    auth,
    collections,
    literature,
    notes,
    search,
    system,
    tags,
    tasks,
)

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(auth.router)
api_v1_router.include_router(literature.router)
api_v1_router.include_router(collections.router)
api_v1_router.include_router(tags.router)
api_v1_router.include_router(notes.router)
api_v1_router.include_router(annotations.router)
api_v1_router.include_router(search.router)
api_v1_router.include_router(tasks.router)
api_v1_router.include_router(system.router)
