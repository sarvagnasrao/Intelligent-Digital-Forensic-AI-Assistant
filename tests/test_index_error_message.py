"""A failed indexing run must say what is missing, not only the socket error."""
from __future__ import annotations


class _Unreachable:
    async def index_artifacts(self, *_args, **_kwargs):
        raise ConnectionError("All connection attempts failed")


def test_index_failure_names_the_services_needed(qt_app):
    from app.ui.pages.artifacts_search_page import IndexWorker

    worker = IndexWorker(_Unreachable(), 1)
    errors: list[str] = []
    worker.error.connect(errors.append)
    worker.run()

    (message,), = [errors]
    assert "Qdrant" in message
    assert "embedding" in message
    assert "All connection attempts failed" in message
