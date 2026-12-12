"""Shared base class for every request (input) schema.

Reaudit4 M-03 (fix5-resume): pydantic-core only rejects lone UTF-16 surrogates (U+D800..U+DFFF)
for *constrained* ``str`` fields (``max_length`` / ``StringConstraints`` force a Rust string
conversion). Plain ``str`` fields (e.g. ``full_text``) and ``list[str]`` items (``authors`` /
``keywords`` / ``tag_ids`` / ``collection_ids``) let them through unchanged; they then reach
SQLite (``first_author_norm`` / ``title_norm`` / TEXT / JSON columns) and blow up with
``UnicodeEncodeError`` -> 500, or get committed and poison later responses.

``SafeRequestModel`` runs a wildcard ``before`` validator on every field of every subclass and
rejects any string (including nested dict keys / list items) that contains a surrogate code
point, so such requests deterministically return 422. Response models must NOT inherit from
this class: legacy rows are scrubbed on read instead of failing the response.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, field_validator

from app.core.input_safety import SURROGATE_ERROR_MESSAGE, json_contains_lone_surrogate


class SafeRequestModel(BaseModel):
    """Base for request bodies: no field value may contain a lone UTF-16 surrogate."""

    @field_validator("*", mode="before")
    @classmethod
    def _reject_lone_surrogates(cls, value: Any) -> Any:
        if json_contains_lone_surrogate(value):
            raise ValueError(SURROGATE_ERROR_MESSAGE)
        return value
