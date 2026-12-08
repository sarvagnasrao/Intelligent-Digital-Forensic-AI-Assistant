"""The identifier and time filters, and the line above the result list."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from app.artifacts.models import EntityType


@dataclass(frozen=True)
class IdentifierFilter:
    entity_type: EntityType
    normalized_value: str
    display: str


@dataclass(frozen=True)
class TimeFilter:
    """Files whose created or modified time is in a range, or is missing.

    ``start`` and ``end`` are aware and inclusive to the second. ``undated``
    ignores them and selects files without that time.
    """

    field: Literal["created", "modified"] = "created"
    start: datetime | None = None
    end: datetime | None = None
    undated: bool = False

    def __post_init__(self):
        # The field name goes into SQL, so only these two exist.
        if self.field not in ("created", "modified"):
            raise ValueError("A time filter is on created or modified")

    def sql_bounds(self) -> tuple[str | None, str | None]:
        """The bounds in the text form SQLite stores: UTC without an offset."""

        def stored(value: datetime | None, fraction: str) -> str | None:
            if value is None:
                return None
            return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S") + fraction

        # No fraction on the start, so a value stored without one still matches.
        return stored(self.start, ""), stored(self.end, ".999999")


def headline(
    count: int, *, query: str, mode: str,
    identifier: IdentifierFilter | None, capped: bool, regex: bool,
    narrowed: bool = False,
) -> str:
    """Say what the list is, without claiming more than the search showed.

    "N files mention x" is used only for a complete, literal match: a stored
    identifier, or an uncapped keyword search with nothing else narrowing it.
    ``narrowed`` says another filter (type, date, evidence, content) is on.
    """
    files = f"{count} file{'' if count == 1 else 's'}"
    results = f"{count} result{'' if count == 1 else 's'}"
    mentions = "mentions" if count == 1 else "mention"
    query = query.strip()
    if not query:
        if narrowed:
            return f"{files} {'matches' if count == 1 else 'match'} these filters"
        if identifier is not None:
            return f"{files} {mentions} {identifier.display}"
        return f"{files} in this case"
    if capped or mode == "Semantic":
        return f"{results} shown"
    if mode == "Keyword" and not (regex or narrowed) and identifier is None:
        return f"{files} {mentions} {query}"
    return f"{results} for {query}"
