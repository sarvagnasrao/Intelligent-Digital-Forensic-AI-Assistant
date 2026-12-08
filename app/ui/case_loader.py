"""Read case data off the window thread, each read with its own session."""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, QThread

from app.ui import qt_threads

logger = logging.getLogger(__name__)


class _Job(QThread):
    def __init__(self, key: str, fn: Callable, done: Callable, failed: Callable):
        super().__init__()
        self.key, self.fn, self.done, self.failed = key, fn, done, failed
        self.ok = False
        self.value: object = None

    def run(self) -> None:
        from app.db import session as db

        try:
            with db.get_session_factory()() as session:
                self.value = self.fn(session)
            self.ok = True
        except Exception as exc:  # noqa: BLE001 - shown on the page that asked
            logger.warning("Could not load %s", self.key, exc_info=True)
            self.value = str(exc)


class CaseLoader(QObject):
    """Deliver only the newest read for each key.

    ``reset()`` forgets everything in flight, so a case switch can never be
    answered with the previous case's rows.
    """

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._jobs: set[_Job] = set()
        self._latest: dict[str, _Job] = {}

    def load(self, key: str, fn: Callable, done: Callable, failed: Callable[[str], None]) -> None:
        job = _Job(key, fn, done, failed)
        self._jobs.add(job)
        self._latest[key] = job
        job.finished.connect(self._deliver)
        qt_threads.track(job)
        job.start()

    def cancel(self, key: str) -> None:
        self._latest.pop(key, None)

    def reset(self) -> None:
        self._latest.clear()

    def busy(self) -> bool:
        return bool(self._jobs)

    def shutdown(self) -> None:
        self.reset()
        for job in list(self._jobs):
            qt_threads.stop(job, wait_ms=2000)

    def _deliver(self) -> None:
        job = self.sender()
        self._jobs.discard(job)
        if self._latest.get(job.key) is not job:
            return
        del self._latest[job.key]
        (job.done if job.ok else job.failed)(job.value)
