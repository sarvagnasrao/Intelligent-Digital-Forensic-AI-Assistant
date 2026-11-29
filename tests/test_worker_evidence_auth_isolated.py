"""P01-02 / SEC-01B — registered-evidence authorization regressions.

The valid per-launch worker token is used on every request, so these tests
exercise the *second* boundary: the worker must resolve its target from an
active case's registered evidence record in a throwaway SQLite database.
No real case file, config or service is touched, and no scan backend runs.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import worker.main as worker_main

TOKEN = "evidence-auth-token-" + "c" * 40
HEADER = {worker_main.WORKER_TOKEN_HEADER: TOKEN}

_SCHEMA = """
CREATE TABLE cases (
    id INTEGER PRIMARY KEY,
    case_id TEXT UNIQUE NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    archived_at TEXT
);
CREATE TABLE evidence (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL,
    evidence_id TEXT NOT NULL,
    source_path TEXT NOT NULL,
    stored_path TEXT,
    removed_at TEXT,
    status TEXT NOT NULL DEFAULT 'registered'
);
CREATE TABLE evidence_hashes (
    id INTEGER PRIMARY KEY,
    evidence_id INTEGER NOT NULL,
    algorithm TEXT NOT NULL,
    hash_value TEXT NOT NULL,
    is_reference INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE examination_jobs (
    id INTEGER PRIMARY KEY,
    job_id TEXT UNIQUE NOT NULL,
    case_id INTEGER NOT NULL,
    evidence_id INTEGER NOT NULL,
    operation TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
);
"""


def _connect(db: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(db)
    connection.row_factory = sqlite3.Row
    return connection


@pytest.fixture
def auth(monkeypatch, tmp_path):
    """Isolated DB + registered file, with a recording stand-in for pytsk3."""
    db = tmp_path / "isolated-idfa.db"
    with _connect(db) as connection:
        connection.executescript(_SCHEMA)
        connection.execute(
            "INSERT INTO cases (id, case_id, status) VALUES (1, 'CASE-1', 'open')"
        )
        connection.execute(
            "INSERT INTO cases (id, case_id, status) VALUES (2, 'CASE-2', 'open')"
        )
        connection.execute(
            "INSERT INTO evidence (id, case_id, evidence_id, source_path, "
            "stored_path, status) VALUES (1, 1, 'E001', ?, ?, 'registered')",
            (str(tmp_path / "registered.dat"), str(tmp_path / "registered.dat")),
        )
        connection.execute(
            "INSERT INTO evidence_hashes (evidence_id, algorithm, hash_value, "
            "is_reference) VALUES (1, 'sha256', ?, 1)",
            ("a" * 64,),
        )

    path = tmp_path / "registered.dat"
    path.write_bytes(b"registered evidence bytes")

    def update(sql: str, params=()) -> None:
        with _connect(db) as connection:
            connection.execute(sql, params)

    def register_job(job_id="JOB-1", case_id=1, evidence_id=1,
                     operation="partition_analysis", status="running") -> None:
        update(
            "INSERT OR REPLACE INTO examination_jobs "
            "(job_id, case_id, evidence_id, operation, status) "
            "VALUES (?, ?, ?, ?, ?)",
            (job_id, case_id, evidence_id, operation, status),
        )

    seen: list[str] = []

    def fake_partitions(image_path: str):
        seen.append(image_path)
        return [{
            "index": 0, "offset": 0, "size": 0,
            "type": "synthetic", "flags": 0, "block_size": 512,
        }]

    monkeypatch.setattr(worker_main, "EVIDENCE_DB_PATH", str(db), raising=False)
    monkeypatch.setattr(worker_main, "EVIDENCE_AUTH_ENABLED", True, raising=False)
    monkeypatch.setattr(worker_main, "PYTSK3_AVAILABLE", True)
    monkeypatch.setattr(worker_main, "get_partitions", fake_partitions)
    return SimpleNamespace(
        db=db, path=path, tmp=tmp_path, update=update,
        register_job=register_job, seen=seen,
    )


@pytest.fixture
def client(auth, monkeypatch):
    """Real FastAPI app with both the launch token and evidence auth active."""
    monkeypatch.setattr(worker_main, "WORKER_TOKEN", TOKEN, raising=False)
    monkeypatch.setattr(worker_main, "WORKER_AUTH_ENABLED", True, raising=False)
    with TestClient(worker_main.app) as test_client:
        yield test_client


def _examine(client, auth, **overrides):
    image_path = overrides.pop("image_path", None)
    payload = {
        "case_id": 1,
        "evidence_id": 1,
        "image_path": str(auth.path if image_path is None else image_path),
        "operation": "partition_analysis",
        "job_id": None,
        "parameters": {},
    }
    payload.update(overrides)
    return client.post("/examine", json=payload, headers=HEADER)


def _registered_request(auth, **overrides):
    from worker.main import ExamineRequest

    payload = {
        "case_id": 1, "evidence_id": 1,
        "image_path": str(auth.path), "operation": "partition_analysis",
    }
    payload.update(overrides)
    return ExamineRequest(**payload)


def test_database_path_comes_from_the_environment_and_launch_fails_closed(
    monkeypatch, tmp_path
):
    real = tmp_path / "idfa.db"
    real.write_bytes(b"")
    monkeypatch.setenv(worker_main.EVIDENCE_DB_ENV, str(real))
    loaded, error = worker_main._load_evidence_db_path()
    assert error is None
    assert os.path.normcase(loaded) == os.path.normcase(str(real.resolve()))

    monkeypatch.setenv(worker_main.EVIDENCE_DB_ENV, str(tmp_path / "absent.db"))
    assert worker_main._load_evidence_db_path() == (None, "registered-evidence database not found")

    monkeypatch.setattr(worker_main, "EVIDENCE_AUTH_ENABLED", False)
    with pytest.raises(SystemExit, match=worker_main.EVIDENCE_DB_ENV):
        worker_main._require_evidence_db_config()


def test_registered_path_is_resolved_from_the_database(client, auth):
    response = _examine(client, auth, image_path=str(auth.path))
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    assert auth.seen == [str(auth.path.resolve())]


def test_arbitrary_image_path_is_rejected_even_with_a_valid_token(client, auth, tmp_path):
    substitute = tmp_path / "attacker.dat"
    substitute.write_bytes(auth.path.read_bytes())
    response = _examine(client, auth, image_path=str(substitute))
    assert response.status_code == 403
    assert auth.seen == []


def test_unknown_evidence_identity_is_rejected(client, auth):
    assert _examine(client, auth, evidence_id=999).status_code == 403
    assert auth.seen == []


def test_cross_case_request_is_rejected(client, auth):
    assert _examine(client, auth, case_id=2).status_code == 403
    assert auth.seen == []


def test_job_must_belong_to_the_same_case_evidence_and_operation(client, auth):
    auth.register_job()

    wrong_evidence = _examine(client, auth, evidence_id=2, job_id="JOB-1")
    assert wrong_evidence.status_code == 403

    wrong_case = _examine(client, auth, case_id=2, job_id="JOB-1")
    assert wrong_case.status_code == 403

    wrong_operation = _examine(client, auth, job_id="JOB-1", operation="deleted_recovery")
    assert wrong_operation.status_code == 403

    unknown_job = _examine(client, auth, job_id="UNKNOWN")
    assert unknown_job.status_code == 403

    auth.update(
        "UPDATE examination_jobs SET status = 'cancelled' WHERE job_id = 'JOB-1'"
    )
    assert _examine(client, auth, job_id="JOB-1").status_code == 403

    auth.update(
        "UPDATE examination_jobs SET status = 'running' WHERE job_id = 'JOB-1'"
    )
    assert _examine(client, auth, job_id="JOB-1").status_code == 200
    assert auth.seen == [str(auth.path.resolve())]


@pytest.mark.parametrize(
    "sql,params",
    [
        ("UPDATE evidence SET removed_at = '2026-01-01T00:00:00+00:00' WHERE id = 1", ()),
        ("UPDATE evidence SET status = 'archived' WHERE id = 1", ()),
        ("UPDATE cases SET status = 'closed' WHERE id = 1", ()),
        ("UPDATE cases SET archived_at = '2026-01-01T00:00:00+00:00' WHERE id = 1", ()),
        ("DELETE FROM evidence_hashes WHERE evidence_id = 1", ()),
    ],
    ids=["removed", "archived-evidence", "closed-case", "archived-case", "no-reference-hash"],
)
def test_removed_archived_and_unreferenced_evidence_are_rejected(client, auth, sql, params):
    auth.update(sql, params)
    response = _examine(client, auth, image_path=str(auth.path))
    assert response.status_code == 403
    assert auth.seen == []


def test_reference_only_evidence_uses_the_registered_source_path(client, auth):
    auth.update("UPDATE evidence SET stored_path = NULL WHERE id = 1")
    response = _examine(client, auth, image_path=str(auth.path))
    assert response.status_code == 200
    assert auth.seen == [str(auth.path.resolve())]


def test_reference_source_substitution_is_rejected(client, auth, tmp_path):
    auth.update("UPDATE evidence SET stored_path = NULL WHERE id = 1")
    substitute = tmp_path / "another-source.dat"
    substitute.write_bytes(auth.path.read_bytes())
    response = _examine(client, auth, image_path=str(substitute))
    assert response.status_code == 403
    assert auth.seen == []


def test_symlinked_caller_path_is_rejected(client, auth, tmp_path):
    link = tmp_path / "link.dat"
    try:
        os.symlink(auth.path, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable on this account: {exc}")
    response = _examine(client, auth, image_path=str(link))
    assert response.status_code == 403
    assert auth.seen == []


def test_symlinked_registered_path_is_rejected(client, auth, tmp_path):
    original = auth.path
    link = tmp_path / "registered-link.dat"
    try:
        os.symlink(original, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable on this account: {exc}")
    auth.update("UPDATE evidence SET source_path = ?, stored_path = ? WHERE id = 1",
                (str(link), str(link)))
    response = _examine(client, auth, image_path=str(link))
    assert response.status_code == 403
    assert auth.seen == []


def test_reparse_directory_component_in_registered_path_is_rejected(
    client, auth, tmp_path
):
    if os.name != "nt":
        pytest.skip("Windows reparse points only")
    real_dir = tmp_path / "real-store"
    real_dir.mkdir()
    image = real_dir / "evidence.dat"
    image.write_bytes(b"inside junction")
    junction = tmp_path / "junction-store"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(real_dir)],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        pytest.skip(f"junction creation unavailable: {result.stderr.strip()}")
    linked = junction / "evidence.dat"
    auth.update("UPDATE evidence SET source_path = ?, stored_path = ? WHERE id = 1",
                (str(linked), str(linked)))
    response = _examine(client, auth, image_path=str(linked))
    assert response.status_code == 403
    assert auth.seen == []


def test_complete_raw_segment_set_is_accepted(client, auth):
    segment = auth.path.with_suffix(".001")
    second = auth.path.with_suffix(".002")
    auth.path.unlink()
    segment.write_bytes(b"part one")
    second.write_bytes(b"part two")
    auth.update("UPDATE evidence SET source_path = ?, stored_path = ? WHERE id = 1",
                (str(segment), str(segment)))
    response = _examine(client, auth, image_path=str(segment))
    assert response.status_code == 200
    assert auth.seen == [str(segment.resolve())]


def test_incomplete_raw_segment_set_is_rejected(client, auth):
    segment = auth.path.with_suffix(".001")
    auth.path.unlink()
    segment.write_bytes(b"part one")
    auth.path.with_suffix(".003").write_bytes(b"orphan part three")
    auth.update("UPDATE evidence SET source_path = ?, stored_path = ? WHERE id = 1",
                (str(segment), str(segment)))
    response = _examine(client, auth, image_path=str(segment))
    assert response.status_code == 403
    assert auth.seen == []


def test_secondary_raw_segment_cannot_be_substituted(client, auth):
    segment = auth.path.with_suffix(".001")
    second = auth.path.with_suffix(".002")
    auth.path.unlink()
    segment.write_bytes(b"part one")
    second.write_bytes(b"part two")
    auth.update("UPDATE evidence SET source_path = ?, stored_path = ? WHERE id = 1",
                (str(segment), str(segment)))
    response = _examine(client, auth, image_path=str(second))
    assert response.status_code == 403
    assert auth.seen == []


@pytest.mark.parametrize("complete", [True, False], ids=["complete-ewf", "gap-ewf"])
def test_ewf_segment_set_is_validated(client, auth, complete):
    first = auth.path.with_name("image.E01")
    second = auth.path.with_name("image.E02")
    auth.path.unlink()
    first.write_bytes(b"ewf one")
    if complete:
        second.write_bytes(b"ewf two")
    else:
        auth.path.with_name("image.E03").write_bytes(b"orphan ewf three")
    auth.update("UPDATE evidence SET source_path = ?, stored_path = ? WHERE id = 1",
                (str(first), str(first)))
    response = _examine(client, auth, image_path=str(first))
    assert response.status_code == (200 if complete else 403)
    assert auth.seen == ([str(first.resolve())] if complete else [])


def test_direct_helper_bypass_is_rejected(client, auth):
    """Calling the helper directly (no route) still hits the DB boundary."""
    request = _registered_request(auth, image_path=str(auth.tmp / "bypass.dat"))
    (auth.tmp / "bypass.dat").write_bytes(b"arbitrary")
    with pytest.raises(HTTPException) as error:
        worker_main._examine_sync_unlocked(request)
    assert error.value.status_code == 403
    assert auth.seen == []


def test_missing_token_still_precedes_evidence_authorization(client, auth):
    payload = {
        "case_id": 1, "evidence_id": 1,
        "image_path": str(auth.path), "operation": "partition_analysis",
    }
    response = client.post("/examine", json=payload)
    assert response.status_code == 401
    assert auth.seen == []


def test_denial_does_not_leak_the_token_or_database_path(client, auth):
    response = _examine(client, auth, image_path=str(auth.tmp / "missing.dat"))
    assert response.status_code == 403
    body = response.text
    assert TOKEN not in body
    assert str(auth.db) not in body
    assert worker_main._DENIAL in body


def test_extract_artifact_requires_a_registered_identity(client, auth, monkeypatch):
    """The byte-read endpoint must not trust image_path on its own either."""
    calls: list[str] = []

    class FakeMeta:
        size = 4
        type = 1

    class FakeFile:
        info = SimpleNamespace(meta=FakeMeta())

        def read_random(self, offset, size):
            return b"data"[:size]

    class FakeFS:
        def open_meta(self, inode):
            return FakeFile()

        def open(self, path):
            return FakeFile()

    fake_pytsk3 = SimpleNamespace(
        FS_Info=lambda img, offset=0: FakeFS(),
        TSK_FS_META_TYPE_REG=1,
        Img_Info=object,
    )
    monkeypatch.setattr(worker_main, "pytsk3", fake_pytsk3, raising=False)
    monkeypatch.setattr(
        worker_main, "_create_img_info",
        lambda path: (calls.append(path), object())[1],
    )
    body = {
        "image_path": str(auth.path),
        "inode": 1,
        "case_id": 1,
        "evidence_id": 1,
    }

    response = client.post("/extract-artifact", json=body, headers=HEADER)
    assert response.status_code == 200
    assert response.content == b"data"
    assert calls == [str(auth.path.resolve())]

    without_identity = {"image_path": str(auth.path), "inode": 1}
    assert client.post(
        "/extract-artifact", json=without_identity, headers=HEADER
    ).status_code == 403

    substituted = {**body, "image_path": str(auth.tmp / "substituted.dat")}
    (auth.tmp / "substituted.dat").write_bytes(b"other")
    assert client.post("/extract-artifact", json=substituted, headers=HEADER).status_code == 403
    assert calls == [str(auth.path.resolve())]


def test_in_process_helpers_without_db_configuration_keep_legacy_behaviour(
    monkeypatch, auth
):
    """Legacy endpoint helpers stay usable without a network boundary.

    A real worker never reaches this state: __main__ refuses to bind without
    IDFA_WORKER_DB_PATH, exactly as it does for the launch token.
    """
    monkeypatch.setattr(worker_main, "EVIDENCE_AUTH_ENABLED", False)
    request = _registered_request(auth)
    response = worker_main._examine_sync_unlocked(request)
    assert response.success is True
    assert auth.seen == [str(auth.path)]
