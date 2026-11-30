"""Persistent case watchlists and deterministic matching.

Watchlists are case-scoped configuration with explicit CRUD. Matching is
deterministic (compiled regex, with a literal fallback for invalid patterns)
and bounded per artifact. Matches are upserted by a content key derived from
stable fields, so re-scanning updates existing rows instead of deleting and
recreating them. Rows no longer produced are marked obsolete (``status``
column when available, otherwise an idempotent marker appended to the excerpt)
and are never deleted.

Proposed migration for Master (not created here): add
``watchlist_matches.match_key VARCHAR(64)`` (indexed),
``watchlist_matches.status VARCHAR(16) NOT NULL DEFAULT 'active'`` and
``watchlists.active BOOLEAN NOT NULL DEFAULT 1``; unique constraint on
``(case_id, match_key)``. The code detects these columns when present and uses
a field-derived key otherwise.
"""
from __future__ import annotations

import hashlib
import re
from itertools import islice

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.models import Watchlist, WatchlistMatch
from app.artifacts.models import Artifact

OBSOLETE_MARKER = "\n[idfa:obsolete]"
MAX_MATCHES_PER_ARTIFACT = 200


def _supports_status() -> bool:
    return hasattr(WatchlistMatch, "status")


def _source_identity(artifact_id: int | None, source_ref: str | None) -> str:
    return f"artifact:{artifact_id}" if artifact_id is not None else f"source:{source_ref or ''}"


def _content_key(
    case_id: int, watchlist_id: int, artifact_id: int | None,
    source_ref: str | None, excerpt: str,
    start: int | None = None, end: int | None = None,
) -> str:
    parts = [
        str(case_id), str(watchlist_id), _source_identity(artifact_id, source_ref),
        hashlib.sha256((excerpt or "").encode("utf-8")).hexdigest()[:32],
    ]
    # A stored match key can carry occurrence offsets; the fallback identity
    # cannot, because offsets are not persisted in the current schema.
    if start is not None and end is not None:
        parts.extend((str(start), str(end)))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _row_key(row: WatchlistMatch) -> str:
    stored_key = getattr(row, "match_key", None)
    if stored_key:
        return stored_key
    clean_excerpt = (row.excerpt or "").split(OBSOLETE_MARKER)[0]
    # The current schema does not persist source_ref on a match, so the
    # fallback identity uses artifact_id plus the excerpt only.
    return _content_key(row.case_id, row.watchlist_id, row.artifact_id, None, clean_excerpt)


def is_obsolete(row: WatchlistMatch) -> bool:
    if getattr(row, "status", None) == "obsolete":
        return True
    return OBSOLETE_MARKER in (row.excerpt or "")


class WatchlistService:
    def __init__(self, session: Session):
        self.session = session

    # ---- Case-scoped CRUD -------------------------------------------------
    def list_watchlists(self, case_id: int) -> list[Watchlist]:
        return list(self.session.execute(
            select(Watchlist).where(Watchlist.case_id == case_id).order_by(Watchlist.id)
        ).scalars().all())

    def create_watchlist(self, case_id: int, name: str, pattern: str) -> Watchlist:
        name = (name or "").strip()
        pattern = (pattern or "").strip()
        if not name or not pattern:
            raise ValueError("Watchlist name and pattern are required")
        if len(name) > 128 or len(pattern) > 512:
            raise ValueError("Watchlist name or pattern exceeds the supported length")
        watchlist = Watchlist(case_id=case_id, name=name, pattern=pattern)
        self.session.add(watchlist)
        self.session.flush()
        return watchlist

    def update_watchlist(
        self, case_id: int, watchlist_id: int,
        *, name: str | None = None, pattern: str | None = None,
    ) -> Watchlist | None:
        watchlist = self.session.scalar(
            select(Watchlist).where(Watchlist.id == watchlist_id, Watchlist.case_id == case_id)
        )
        if watchlist is None:
            return None
        if name is not None:
            name = name.strip()
            if not name or len(name) > 128:
                raise ValueError("Watchlist name must be 1-128 characters")
            watchlist.name = name
        if pattern is not None:
            pattern = pattern.strip()
            if not pattern or len(pattern) > 512:
                raise ValueError("Watchlist pattern must be 1-512 characters")
            watchlist.pattern = pattern
        self.session.flush()
        return watchlist

    def delete_watchlist(self, case_id: int, watchlist_id: int) -> bool:
        """Delete a case-scoped watchlist configuration.

        Findings already created from its matches are independent rows and are
        not altered. If the proposed ``watchlists.active`` column is present
        the configuration is deactivated instead of removed, preserving the
        historical match rows.
        """
        watchlist = self.session.scalar(
            select(Watchlist).where(Watchlist.id == watchlist_id, Watchlist.case_id == case_id)
        )
        if watchlist is None:
            return False
        if hasattr(Watchlist, "active"):
            watchlist.active = False
        else:
            # Current schema has no watchlist status column: removing the
            # configuration cascades its derived matches. Findings already
            # created from those matches are independent rows and survive.
            self.session.delete(watchlist)
        self.session.flush()
        return True

    # ---- Deterministic matching ------------------------------------------
    def list_matches(self, case_id: int, limit: int = 200) -> list[WatchlistMatch]:
        """Return bounded, case-scoped watchlist matches for investigator review."""
        from sqlalchemy import select

        return list(self.session.execute(
            select(WatchlistMatch)
            .where(WatchlistMatch.case_id == case_id)
            .order_by(WatchlistMatch.id.desc())
            .limit(max(1, min(int(limit), 500)))
        ).scalars().all())

    def scan(self, case_id: int) -> int:
        watchlists = self.list_watchlists(case_id)
        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        existing = list(self.session.execute(
            select(WatchlistMatch).where(WatchlistMatch.case_id == case_id)
        ).scalars().all())
        by_key: dict[str, WatchlistMatch] = {}
        for row in existing:
            by_key.setdefault(_row_key(row), row)

        has_status = _supports_status()
        has_match_key = hasattr(WatchlistMatch, "match_key")
        seen: set[str] = set()
        written = 0
        for watchlist in watchlists:
            if hasattr(watchlist, "active") and not watchlist.active:
                continue
            try:
                pattern = re.compile(watchlist.pattern, re.IGNORECASE)
            except re.error:
                pattern = re.compile(re.escape(watchlist.pattern), re.IGNORECASE)
            for artifact in artifacts:
                text = artifact.content_text or ""
                source_ref = artifact.artifact_id or artifact.source_path
                for match in islice(pattern.finditer(text), MAX_MATCHES_PER_ARTIFACT):
                    start = max(0, match.start() - 80)
                    end = min(len(text), match.end() + 80)
                    excerpt = text[start:end]
                    if has_match_key:
                        key = _content_key(
                            case_id, watchlist.id, artifact.id, source_ref, excerpt,
                            start=match.start(), end=match.end(),
                        )
                    else:
                        # Match the field-derived key used for existing rows.
                        key = _content_key(
                            case_id, watchlist.id, artifact.id, None, excerpt,
                        )
                    seen.add(key)
                    row = by_key.get(key)
                    if row is None:
                        row = WatchlistMatch(
                            watchlist_id=watchlist.id,
                            case_id=case_id,
                            artifact_id=artifact.id,
                            excerpt=excerpt,
                        )
                        if has_status:
                            row.status = "active"
                        if has_match_key:
                            row.match_key = key
                        self.session.add(row)
                        by_key[key] = row
                        written += 1
                    elif has_status and row.status == "obsolete":
                        row.status = "active"
                        row.excerpt = (row.excerpt or "").split(OBSOLETE_MARKER)[0]
                        written += 1
        for key, row in by_key.items():
            if key in seen:
                continue
            if has_status:
                if row.status != "obsolete":
                    row.status = "obsolete"
            elif OBSOLETE_MARKER not in (row.excerpt or ""):
                row.excerpt = (row.excerpt or "") + OBSOLETE_MARKER
        self.session.flush()
        return written
