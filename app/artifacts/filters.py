"""The identifier filter and the line above the result list."""
from __future__ import annotations

from dataclasses import dataclass

from app.artifacts.models import EntityType


@dataclass(frozen=True)
class IdentifierFilter:
    entity_type: EntityType
    normalized_value: str
    display: str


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
