"""Investigators can create cases; a slow health check is not "Not running"."""
from __future__ import annotations

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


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


def test_an_investigator_can_create_a_case(qt_app, database, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from app.auth.models import Case, User, UserRole
    from app.ui.pages import case_management_page as module

    with database.session_scope() as session:
        user = User(
            username="inv", email="inv@example.test", password_hash="x",
            full_name="Ivy", role=UserRole.INVESTIGATOR,
        )
        session.add(user)

    class Dialog:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def get_data(self):
            return {
                "case_id": "CASE-2026-009", "title": "Mine", "description": "",
                "objective": "", "priority": "medium", "assignee_id": None, "status": "open",
            }

    failures: list[str] = []
    monkeypatch.setattr(module, "NewCaseDialog", Dialog)
    monkeypatch.setattr(module.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(module.QMessageBox, "critical", lambda *a: failures.append(a[2]))
    page = module.CaseManagementPage(nav_controller=None)
    monkeypatch.setattr(page, "refresh", lambda: None)
    page.current_user = user

    page._on_new_case()

    assert failures == []
    with database.session_scope() as session:
        assert [case.case_id for case in session.query(Case)] == ["CASE-2026-009"]


class SlowHealth(BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(2.0)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def worker_status(monkeypatch, port):
    from app.util import services

    monkeypatch.setenv("WORKER__URL", f"http://127.0.0.1:{port}")
    from app import config as config_module

    config_module.clear_config_cache()
    monkeypatch.setattr(services.procs, "is_alive", lambda name: False)
    return next(item for item in services.statuses() if item.key == services.WORKER)


def test_a_slow_worker_health_check_still_counts_as_running(config_home, monkeypatch):
    from app.util import services

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHealth)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status = worker_status(monkeypatch, server.server_address[1])
    finally:
        server.shutdown()

    assert status.state == services.RUNNING


def test_a_stopped_worker_is_still_reported_as_not_running(config_home, monkeypatch):
    from app.util import services

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    assert worker_status(monkeypatch, port).state == services.STOPPED
