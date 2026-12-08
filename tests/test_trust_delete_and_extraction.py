"""Artifact deletion, and extraction when a partition cannot be mounted."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QMessageBox

import worker.main as worker
from app.artifacts.models import Artifact
from app.artifacts.service import SearchService
from app.auth.models import User, UserRole
from app.ui.base import CaseContext
from tests.test_search import add_artifact, session  # noqa: F401


def make_artifact(session):  # noqa: F811
    return add_artifact(
        session, artifact_id="ART-DEL-1", name="delete-me.txt",
        path="/delete-me.txt", content="temporary",
    )


@pytest.mark.parametrize("role", [UserRole.INVESTIGATOR, UserRole.READ_ONLY])
def test_delete_button_in_the_case_shell(qt_app, monkeypatch, session, role):  # noqa: F811
    from app.ui.main_window import CaseShell

    user = session.query(User).one()
    user.role = role
    session.commit()
    key = make_artifact(session).id

    class Nav:
        sidebar_collapsed = False

        def get_current_user(self):
            return user

    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    for kind in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, kind, lambda _p, _t, text, *a: shown.append(text))

    shell = CaseShell(Nav())
    page = shell.artifacts_page
    page.set_search_service(SearchService(session))
    page.set_case_context(CaseContext(1, "CASE-1", "Case", "open", "normal", "T"))
    page.detail_pane.set_artifact(session.get(Artifact, key))

    page.detail_pane.delete_button.click()

    if role == UserRole.READ_ONLY:
        assert session.get(Artifact, key) is not None
        assert shown
        assert "Read-only" in shown[0]
    else:
        assert shown == []
        assert session.get(Artifact, key) is None
    shell.deleteLater()


@pytest.mark.parametrize("operation", ["file_extraction", "artifact_extraction"])
@pytest.mark.parametrize("bad_offset", [100, 300, None])
def test_extraction_survives_an_unmountable_partition(
    monkeypatch, tmp_path, operation, bad_offset
):
    image = tmp_path / "evidence.img"
    image.touch()
    offsets = [100, 200, 300]
    monkeypatch.setattr(worker, "get_partitions", lambda _: [{"offset": o} for o in offsets])

    def mount(_, offset):
        # bad_offset None means that no partition at all can be mounted.
        failed = bad_offset is None or offset == bad_offset
        monkeypatch.setattr(worker, "_fs_info", None if failed else object())
        return {"error": "unsupported"} if failed else {"fs_type": "test"}

    monkeypatch.setattr(worker, "get_filesystem_info", mount)
    monkeypatch.setattr(
        worker, "walk_and_extract_artifacts", lambda _i, offset, **kw: [{"name": f"f{offset}"}]
    )

    response = worker._examine_sync(worker.ExamineRequest(
        case_id=1, evidence_id=1, image_path=str(image), operation=operation,
    ))

    if bad_offset is None:
        assert not response.success
        return
    assert response.success, response.error
    assert [r["data"]["partition_offset"] for r in response.results
            if r["type"] == "artifacts"] == [o for o in offsets if o != bad_offset]
    assert [r["data"]["partition_offset"] for r in response.results
            if r["type"] == "partition_warning"] == [bad_offset]
