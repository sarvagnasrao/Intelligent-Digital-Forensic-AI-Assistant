"""Shared test fixtures.

Every test runs against a throwaway configuration directory so the real
``%APPDATA%\\IDFA\\config.yaml`` and the user's case data are never touched.
The environment variable is set at import time, before any ``app`` module
reads the configuration path.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

WORKSPACE = Path(__file__).resolve().parents[1]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

# Must happen before app.config is imported anywhere in the test session.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# The offscreen platform ships no fonts; without a font folder text has no
# width and layout tests give different answers alone than in the full suite.
if sys.platform == "win32" and Path(r"C:\Windows\Fonts").is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ["IDFA_CONFIG_DIR"] = str(
    Path(tempfile.mkdtemp(prefix="idfa_pytest_settings_")) / "config"
)


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    """Point ``app.config`` at an empty per-test configuration directory."""
    from app import config as config_module

    home = tmp_path / "config"
    monkeypatch.setenv("IDFA_CONFIG_DIR", str(home))
    config_module.clear_config_cache()
    yield home
    config_module.clear_config_cache()


@pytest.fixture
def data_dir(tmp_path):
    """An existing, writable data root."""
    root = tmp_path / "data"
    root.mkdir()
    return root


@pytest.fixture(scope="session")
def qt_app():
    """One QApplication for the whole session; widgets need it to exist."""
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _release_qt_widgets():
    """Delete the top-level widgets a test left behind.

    A closed window is not a deleted one: every case shell a test builds stays
    alive (about 1,500 widgets each), and the app-wide theme and style work
    in later tests then walks all of them.
    """
    yield
    try:
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return
    app = QApplication.instance()
    if app is None:
        return
    for widget in app.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class CaseFactory:
    """A case with one admin investigator in a temporary database."""

    def __init__(self, session, data_dir: Path):
        from app.auth.models import Case, User, UserRole

        self.session = session
        self.data_dir = data_dir
        self.user = self._add(User(
            username="admin", email="admin@example.test", password_hash="x",
            full_name="Case Investigator", role=UserRole.ADMIN,
        ))
        self.case = self._add(Case(case_id="CASE-1", title="Seal case", created_by_id=self.user.id))
        self._count = 0

    def _add(self, row):
        self.session.add(row)
        self.session.commit()
        return row

    def _next(self) -> int:
        self._count += 1
        return self._count

    def evidence(self, name="disk.E01", status=None, stored=True):
        from app.evidence.models import Evidence, EvidenceStatus

        number = self._next()
        folder = self.data_dir / f"evidence{number}"
        path = folder / name
        size = 0
        if stored:
            folder.mkdir()
            path.write_bytes(b"x" * 64)
            size = 64
        return self._add(Evidence(
            evidence_id=f"EVD-{number}", case_id=self.case.id, name=name,
            source_path=str(path), stored_path=str(path) if stored else None,
            size_bytes=size, status=status or EvidenceStatus.REGISTERED,
            registered_by_id=self.user.id,
        ))

    def artifact(self, evidence, name, text="", created=None, modified=None, job=None):
        from app.artifacts.models import Artifact, ArtifactType

        return self._add(Artifact(
            artifact_id=f"ART-{self._next()}", case_id=self.case.id, evidence_id=evidence.id,
            examination_job_id=job.id if job else None, artifact_type=ArtifactType.FILE,
            name=name, content_text=text, created_time=created, modified_time=modified,
        ))

    def entity(self, artifact, entity_type, value, start=None, end=None):
        from app.artifacts.models import Entity

        return self._add(Entity(
            entity_id=f"ENT-{self._next()}", case_id=self.case.id, artifact_id=artifact.id,
            entity_type=entity_type, value=value, normalized_value=value.lower(),
            start_offset=start, end_offset=end, extractor="regex",
        ))

    def relationship(self, left, right, status="pending", score=1.0):
        import json

        from app.analysis.models import EntityRelationship, RelationshipStatus

        artifacts = sorted({left.artifact_id, right.artifact_id})
        return self._add(EntityRelationship(
            case_id=self.case.id,
            left_type=left.entity_type.value, left_value=left.normalized_value,
            right_type=right.entity_type.value, right_value=right.normalized_value,
            status=RelationshipStatus(status), score=score,
            shared_count=len(artifacts), artifact_ids_json=json.dumps(artifacts),
        ))


@pytest.fixture
def case_factory(config_home, data_dir):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.config import Config, save_config, set_data_dir
    from app.db import Base, load_all_models

    save_config(set_data_dir(Config(), data_dir))
    load_all_models()
    engine = create_engine(f"sqlite+pysqlite:///{(data_dir / 'case.db').as_posix()}")
    Base.metadata.create_all(engine)
    sessions = []

    def build() -> CaseFactory:
        sessions.append(Session(engine, expire_on_commit=False))
        return CaseFactory(sessions[-1], data_dir)

    yield build
    for session in sessions:
        session.close()
    engine.dispose()
