"""Persistent case watchlists and deterministic matching."""
from __future__ import annotations

import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analysis.models import Watchlist, WatchlistMatch
from app.artifacts.models import Artifact


class WatchlistService:
    def __init__(self, session: Session):
        self.session = session

    def scan(self, case_id: int) -> int:
        watchlists = list(self.session.execute(
            select(Watchlist).where(Watchlist.case_id == case_id)
        ).scalars().all())
        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        # Clear previous matches for this case to deduplicate.
        self.session.execute(delete(WatchlistMatch).where(WatchlistMatch.case_id == case_id))
        written = 0
        for watchlist in watchlists:
            try:
                pattern = re.compile(watchlist.pattern, re.IGNORECASE)
            except re.error:
                pattern = re.compile(re.escape(watchlist.pattern), re.IGNORECASE)
            for artifact in artifacts:
                text = artifact.content_text or ""
                for match in pattern.finditer(text):
                    start = max(0, match.start() - 80)
                    end = min(len(text), match.end() + 80)
                    self.session.add(WatchlistMatch(
                        watchlist_id=watchlist.id,
                        case_id=case_id,
                        artifact_id=artifact.id,
                        excerpt=text[start:end],
                    ))
                    written += 1
        self.session.flush()
        return written