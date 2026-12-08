"""Reports must generate for the signed-in user; searching must stay on the GUI thread."""
from __future__ import annotations

import threading
import time

import pytest

from app.ui.base import CaseContext


@pytest.fixture
def database(config_home, data_dir, monkeypatch):
    from app.config import Config, save_config, set_data_dir
    from app.db import load_all_models
    from app.db import session as db

    save_config(set_data_dir(Config(), data_dir))
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_session_factory", None)
    load_all_models()
    db.init_db()
    yield db
    db.get_engine().dispose()


def make_case(db):
    from app.auth.models import Case, User, UserRole

    with db.session_scope() as session:
        user = User(
            username="inv", email="inv@example.test", password_hash="x",
            full_name="Ivy Investigator", role=UserRole.INVESTIGATOR,
        )
        session.add(user)
        session.flush()
        case = Case(case_id="C-1", title="Case", created_by_id=user.id)
        session.add(case)
        session.flush()
        return case.id, user.id


def test_report_worker_generates_for_a_real_investigator(qt_app, database):
    from app.reports.service import ReportService
    from app.ui.pages.reports_page import ReportWorker

    case_id, user_id = make_case(database)
    with database.session_scope() as session:
        template_id = ReportService(session).default_template().template_id
    worker = ReportWorker(
        case_id=case_id, title="Report", sections=["summary"],
        template_id=template_id, generated_by_id=user_id,
        generated_by_name="Ivy Investigator",
    )
    done, errors = [], []
    worker.finished.connect(done.append)
    worker.error.connect(errors.append)

    worker.run()

    assert errors == []
    assert done
    assert done[0]["file_size"] > 0


def test_report_page_attributes_to_whoever_is_signed_in_now(qt_app):
    from types import SimpleNamespace

    from app.ui.pages.reports_page import ReportsPage

    first = SimpleNamespace(id=1, full_name="First", username="first")
    second = SimpleNamespace(id=2, full_name="Second", username="second")

    class Nav:
        def get_current_user(self):
            return second

    class Service:
        def list_templates(self):
            return []

        def default_template(self):
            raise RuntimeError("no templates")

    page = ReportsPage(nav=Nav())
    page.set_report_service(Service(), first)

    assert page._active_user() is second


class EmptySearch:
    def list_case_evidence(self, case_id):
        return []

    def list_case_artifacts(self, case_id, *args, **kwargs):
        return []

    async def keyword_search(self, case_id, query, *args, **kwargs):
        return []


def wait_for(qt_app, predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        qt_app.processEvents()
        if predicate():
            return
        time.sleep(0.005)
    assert predicate()


@pytest.mark.parametrize("fails", [False, True])
def test_search_results_arrive_on_the_gui_thread(qt_app, monkeypatch, fails):
    from app.ui.pages.artifacts_search_page import ArtifactsSearchPage

    class Search(EmptySearch):
        async def keyword_search(self, case_id, query, *args, **kwargs):
            if fails:
                raise RuntimeError("boom")
            return []

    seen: list[int] = []
    page = ArtifactsSearchPage()
    name = "_on_search_error" if fails else "_on_search_finished"
    monkeypatch.setattr(page, name, lambda value: seen.append(threading.get_ident()))
    page.set_search_service(Search())
    page.set_case_context(CaseContext(1, "C-1", "Case", "open", "normal", "T"))
    page.mode_tabs.setCurrentIndex(0)
    page.query_edit.setText("invoice")

    page._on_search()
    wait_for(qt_app, lambda: seen and not page._search_active)

    assert seen == [threading.get_ident()]
    page.deleteLater()
