"""P01-01 / SEC-01A — per-launch worker authentication regressions.

These tests exercise the real FastAPI app with the module-level credential
switched on, so they fail if a sensitive route loses its dependency or accepts
a missing/rotated/unrelated token. No test contacts a real Ollama, Qdrant or
disk image.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import worker.main as worker_main

TOKEN = "launch-token-" + "a" * 40
OTHER_TOKEN = "unrelated-worker-token-" + "b" * 40

# method, path, JSON body — every non-public route on the worker.
SENSITIVE_ROUTES = [
    ("GET", "/examine/JOB/batch", None),
    ("POST", "/examine/JOB/batch/1/ack", None),
    ("GET", "/examine/JOB/progress", None),
    ("POST", "/examine", {
        "case_id": 1, "evidence_id": 1,
        "image_path": "C:/definitely/not/here.img", "operation": "partition_analysis",
    }),
    ("POST", "/examine/JOB/cancel", None),
    ("POST", "/examine/JOB/pause", None),
    ("POST", "/examine/JOB/resume", None),
    ("POST", "/extract-artifact", {"image_path": "C:/definitely/not/here.img"}),
    ("POST", "/generate", {"case_id": 1, "question": "synthetic"}),
    ("POST", "/search", {"case_id": 1, "query": "synthetic"}),
    ("POST", "/embed", {"texts": []}),
]
ROUTE_IDS = [f"{method} {path}" for method, path, _ in SENSITIVE_ROUTES]


async def _offline_ollama():
    return False, False


async def _offline_qdrant():
    return False


async def _no_embeddings(_texts):
    return []


async def _no_provider(*_args, **_kwargs):
    return "stub reply"


@pytest.fixture
def secured(monkeypatch):
    """The real worker app, secured with a per-launch token and inert backends."""
    monkeypatch.setattr(worker_main, "WORKER_TOKEN", TOKEN, raising=False)
    monkeypatch.setattr(worker_main, "WORKER_AUTH_ENABLED", True, raising=False)
    monkeypatch.setattr(worker_main, "PYTSK3_AVAILABLE", False)
    monkeypatch.setattr(worker_main, "_probe_ollama", _offline_ollama)
    monkeypatch.setattr(worker_main, "_probe_qdrant", _offline_qdrant)
    monkeypatch.setattr(worker_main, "get_embeddings", _no_embeddings)
    monkeypatch.setattr(worker_main, "call_ollama", _no_provider)
    monkeypatch.setattr(worker_main, "call_openai_compatible", _no_provider)
    with TestClient(worker_main.app) as client:
        yield client


def _call(client, method, path, body, headers=None):
    if method == "GET":
        return client.get(path, headers=headers)
    if body is None:
        return client.post(path, headers=headers)
    return client.post(path, json=body, headers=headers)


def test_token_file_is_random_and_readable_by_the_worker(tmp_path):
    first = tmp_path / "one" / "worker.token"
    second = tmp_path / "two" / "worker.token"
    token_a = worker_main.write_worker_token_file(first)
    token_b = worker_main.write_worker_token_file(second)

    assert token_a != token_b
    assert len(token_a) >= 32
    assert not any(char.isspace() for char in token_a)
    assert worker_main._read_token_file(str(first)) == token_a
    if os.name != "nt":
        assert first.stat().st_mode & 0o077 == 0  # owner-only on POSIX


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL check")
def test_token_file_is_owner_only_on_windows(tmp_path):
    import subprocess

    path = tmp_path / "worker.token"
    worker_main.write_worker_token_file(path)
    user = "\\".join(
        part for part in (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME")) if part
    )
    result = subprocess.run(
        ["icacls", str(path)], capture_output=True, text=True, check=True
    )
    assert user in result.stdout
    assert "Everyone" not in result.stdout
    assert "BUILTIN\\Users" not in result.stdout


def test_worker_loads_the_token_path_only_from_the_environment(monkeypatch, tmp_path):
    path = tmp_path / "worker.token"
    token = worker_main.write_worker_token_file(path)
    monkeypatch.setenv(worker_main.TOKEN_FILE_ENV, str(path))

    assert worker_main._load_worker_token() == (token, None)
    # The environment holds the file path, never the secret itself.
    assert token not in os.environ[worker_main.TOKEN_FILE_ENV]
    assert not any(part == token for part in Path(os.environ[worker_main.TOKEN_FILE_ENV]).parts)


def test_missing_or_invalid_token_file_is_reported(monkeypatch, tmp_path):
    monkeypatch.setenv(worker_main.TOKEN_FILE_ENV, str(tmp_path / "absent.token"))
    token, error = worker_main._load_worker_token()
    assert token is None and error

    bad = tmp_path / "short.token"
    bad.write_text("too-short", encoding="ascii")
    monkeypatch.setenv(worker_main.TOKEN_FILE_ENV, str(bad))
    assert worker_main._load_worker_token()[0] is None


def test_launch_refuses_to_bind_without_a_token(monkeypatch):
    monkeypatch.setattr(worker_main, "WORKER_AUTH_ENABLED", False)
    monkeypatch.setattr(worker_main, "WORKER_TOKEN_ERROR", None)
    with pytest.raises(SystemExit, match=worker_main.TOKEN_FILE_ENV):
        worker_main._require_launch_token_config()


def test_health_is_the_only_public_route(secured):
    assert secured.get("/health").status_code == 200
    assert secured.get("/openapi.json").status_code == 404
    assert secured.get("/docs").status_code == 404

    api_paths = {
        route.path for route in worker_main.app.routes if hasattr(route, "dependant")
    }
    protected = {
        route.path
        for route in worker_main.app.routes
        if hasattr(route, "dependant")
        and any(
            dependency.call is worker_main.require_worker_auth
            for dependency in route.dependant.dependencies
        )
    }
    assert "/health" in api_paths
    assert api_paths - {"/health"} == protected
    assert len(protected) == len(SENSITIVE_ROUTES)


@pytest.mark.parametrize("method,path,body", SENSITIVE_ROUTES, ids=ROUTE_IDS)
def test_missing_token_is_rejected_on_every_sensitive_route(secured, method, path, body):
    response = _call(secured, method, path, body)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("method,path,body", SENSITIVE_ROUTES, ids=ROUTE_IDS)
def test_invalid_token_is_rejected_on_every_sensitive_route(secured, method, path, body):
    response = _call(
        secured, method, path, body,
        headers={worker_main.WORKER_TOKEN_HEADER: OTHER_TOKEN},
    )
    assert response.status_code == 401


@pytest.mark.parametrize("method,path,body", SENSITIVE_ROUTES, ids=ROUTE_IDS)
def test_valid_token_reaches_every_sensitive_route(secured, method, path, body):
    header = {worker_main.WORKER_TOKEN_HEADER: TOKEN}
    response = _call(secured, method, path, body, headers=header)
    assert response.status_code != 401

    # The standard bearer spelling is accepted for ordinary httpx clients too.
    bearer = {"Authorization": f"Bearer {TOKEN}"}
    assert _call(secured, method, path, body, headers=bearer).status_code != 401


def test_unrelated_worker_credential_is_rejected(secured):
    """A process on the port with a different per-launch token is not ours."""
    response = secured.post(
        "/embed", json={"texts": []},
        headers={worker_main.WORKER_TOKEN_HEADER: OTHER_TOKEN},
    )
    assert response.status_code == 401


def test_rotation_rejects_the_previous_launch_token(secured, monkeypatch):
    progress = "/examine/JOB/progress"
    assert secured.get(
        progress, headers={worker_main.WORKER_TOKEN_HEADER: TOKEN}
    ).status_code == 200

    # A restart writes a new token; the old credential stops working at once.
    monkeypatch.setattr(worker_main, "WORKER_TOKEN", OTHER_TOKEN)
    assert secured.get(
        progress, headers={worker_main.WORKER_TOKEN_HEADER: OTHER_TOKEN}
    ).status_code == 200
    assert secured.get(
        progress, headers={worker_main.WORKER_TOKEN_HEADER: TOKEN}
    ).status_code == 401
