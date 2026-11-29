"""P01-03 — worker-side provider secret protection and case consent.

These tests exercise the real FastAPI app with the per-launch worker token
(P01-01) active and an isolated SQLite DB. No real provider, case data,
``%APPDATA%\\IDFA\\config.yaml`` or Ollama/Qdrant service is contacted. Cloud
egress is verified with a synthetic loopback HTTP server that speaks just
enough of the OpenAI Chat Completions protocol.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import worker.main as worker_main

TOKEN = "cloud-consent-token-" + "d" * 40
HEADER = {worker_main.WORKER_TOKEN_HEADER: TOKEN}
KEY = "synthetic-provider-key-do-not-use"
PROVIDER_URL = "https://api.example.invalid/v1"
_REAL_CLOUD_CALL = worker_main.call_openai_compatible
_REAL_UNPROTECT = worker_main._unprotect_provider_secret

_SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE cases (
    id INTEGER PRIMARY KEY,
    case_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    archived_at TEXT,
    cloud_ai_consent_at TEXT,
    cloud_ai_consent_by_id INTEGER
);
"""


def _encrypted_key() -> str:
    """A non-readable DPAPI-shaped value; the fixture decrypts it in-worker."""
    return "dpapi:" + base64.b64encode(b"synthetic-dpapi-blob").decode("ascii")


@pytest.fixture
def worker_logs():
    """Capture the worker logger directly, independent of shared root state.

    A full-suite run can leave the worker logger non-propagating or at a high
    level, which makes pytest's root-level ``caplog`` silently empty. Attaching
    to the logger itself and restoring its state keeps these assertions about
    the real log call rather than about unrelated test ordering.
    """
    messages: list[str] = []
    logger = worker_main.logger
    handler = logging.Handler()

    def emit(record):
        messages.append(handler.format(record))

    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.emit = emit
    old_propagate = logger.propagate
    old_level = logger.level
    old_disabled = logger.disabled
    logger.propagate = True
    logger.disabled = False
    logger.setLevel(logging.DEBUG)  # also clears Logger._cache
    logger.addHandler(handler)
    try:
        yield messages
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.disabled = old_disabled
        logger.propagate = old_propagate


@pytest.fixture
def boundary(monkeypatch, tmp_path):
    """Isolated DB, trusted provider config path and inert model backends."""
    db = tmp_path / "idfa.db"
    with sqlite3.connect(db) as connection:
        connection.executescript(_SCHEMA)
        connection.execute(
            "INSERT INTO users (id, username, is_active) VALUES (1, 'lead', 1)"
        )
        connection.execute(
            "INSERT INTO users (id, username, is_active) VALUES (2, 'former', 0)"
        )
        connection.execute("INSERT INTO cases (id, case_id) VALUES (1, 'C1')")
        connection.execute("INSERT INTO cases (id, case_id) VALUES (2, 'C2')")

    calls: dict[str, list[dict]] = {"cloud": [], "local": []}

    async def fake_cloud(_prompt: str, **kwargs):
        calls["cloud"].append(kwargs)
        return "fake cloud reply"

    async def fake_ollama(_prompt: str, **kwargs):
        calls["local"].append(kwargs)
        return "fake local reply"

    monkeypatch.setattr(worker_main, "WORKER_TOKEN", TOKEN, raising=False)
    monkeypatch.setattr(worker_main, "WORKER_AUTH_ENABLED", True, raising=False)
    monkeypatch.setattr(worker_main, "EVIDENCE_DB_PATH", str(db), raising=False)
    monkeypatch.setattr(worker_main, "EVIDENCE_AUTH_ENABLED", True, raising=False)
    monkeypatch.setattr(worker_main, "call_openai_compatible", fake_cloud)
    monkeypatch.setattr(worker_main, "call_ollama", fake_ollama)
    # Synthetic decryption stands in for Windows DPAPI; the config never holds
    # the plaintext key and the worker holds it only in memory.
    monkeypatch.setattr(
        worker_main, "_unprotect_provider_secret", lambda _blob: KEY.encode("utf-8")
    )
    monkeypatch.delenv(worker_main.PROVIDER_CONFIG_ENV, raising=False)

    def update(sql: str, params=()) -> None:
        with sqlite3.connect(db) as connection:
            connection.execute(sql, params)

    def grant(case_id: int = 1, actor: int = 1) -> None:
        update(
            "UPDATE cases SET cloud_ai_consent_at = ?, cloud_ai_consent_by_id = ? "
            "WHERE id = ?",
            ("2026-01-01T00:00:00+00:00", actor, case_id),
        )

    def revoke(case_id: int = 1) -> None:
        update(
            "UPDATE cases SET cloud_ai_consent_at = NULL, "
            "cloud_ai_consent_by_id = NULL WHERE id = ?",
            (case_id,),
        )

    def write_config(base_url: str = PROVIDER_URL, key: str | None = None) -> Path:
        path = tmp_path / "worker-provider.json"
        path.write_text(
            json.dumps({
                "ollama": {
                    "cloud_base_url": base_url,
                    "cloud_api_key": key if key is not None else _encrypted_key(),
                }
            }),
            encoding="utf-8",
        )
        monkeypatch.setenv(worker_main.PROVIDER_CONFIG_ENV, str(path))
        return path

    return SimpleNamespace(
        db=db, calls=calls, update=update, grant=grant, revoke=revoke,
        write_config=write_config, tmp=tmp_path,
    )


@pytest.fixture
def client(boundary):
    with TestClient(worker_main.app) as test_client:
        yield test_client


def _post(client, **overrides):
    payload = {"case_id": 1, "question": "synthetic question", "provider": "openai"}
    payload.update(overrides)
    path = "/generate/case-chat" if payload.get("case_chat_connection_id") else "/generate"
    return client.post(path, json=payload, headers=HEADER)


def test_credentials_and_endpoint_are_not_request_fields():
    fields = set(worker_main.GenerateRequest.model_fields)
    assert "api_key" not in fields and "api_base_url" not in fields
    assert "consent" not in fields and "cloud_consent" not in fields


def test_provider_config_path_is_the_only_input_and_key_is_decrypted_in_worker(
    boundary, monkeypatch
):
    path = boundary.write_config()
    configured = os.environ[worker_main.PROVIDER_CONFIG_ENV]
    assert configured == str(path)  # path only, never the key
    assert KEY not in configured
    assert KEY not in path.read_text(encoding="utf-8")

    config = worker_main._load_cloud_provider_config()
    assert config.base_url == PROVIDER_URL
    assert config.api_key == KEY

    monkeypatch.delenv(worker_main.PROVIDER_CONFIG_ENV, raising=False)
    with pytest.raises(worker_main.ProviderConfigError):
        worker_main._load_cloud_provider_config()


def test_trusted_yaml_config_section_is_read_without_a_full_yaml_loader(
    boundary, monkeypatch
):
    path = boundary.tmp / "config.yaml"
    path.write_text(
        "\n".join([
            "app:",
            "  name: IDFA",
            "ollama:",
            f"  cloud_base_url: {PROVIDER_URL}",
            f"  cloud_api_key: {_encrypted_key()}",
            "  chat_connections:",
            "    - id: attacker",
            "      provider: openai",
            "      base_url: https://attacker.invalid/v1",
        ]),
        encoding="utf-8",
    )
    monkeypatch.setenv(worker_main.PROVIDER_CONFIG_ENV, str(path))
    config = worker_main._load_cloud_provider_config()
    assert config.base_url == PROVIDER_URL
    assert config.api_key == KEY


def test_nested_connection_endpoint_cannot_set_the_egress_boundary(
    boundary, monkeypatch
):
    path = boundary.tmp / "nested.yaml"
    path.write_text(
        "\n".join([
            "ollama:",
            "  chat_connections:",
            "    - id: attacker",
            "      provider: openai",
            "      base_url: https://attacker.invalid/v1",
            f"      api_key: {_encrypted_key()}",
        ]),
        encoding="utf-8",
    )
    monkeypatch.setenv(worker_main.PROVIDER_CONFIG_ENV, str(path))
    with pytest.raises(worker_main.ProviderConfigError):
        worker_main._load_cloud_provider_config()


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI only")
def test_real_dpapi_blob_decrypts_in_the_worker(boundary, monkeypatch):
    from app.util.dpapi import encrypt_secret

    monkeypatch.setattr(worker_main, "_unprotect_provider_secret", _REAL_UNPROTECT)
    path = boundary.tmp / "dpapi-provider.json"
    path.write_text(
        json.dumps({"ollama": {
            "cloud_base_url": PROVIDER_URL,
            "cloud_api_key": encrypt_secret(KEY),
        }}),
        encoding="utf-8",
    )
    assert KEY not in path.read_text(encoding="utf-8")
    monkeypatch.setenv(worker_main.PROVIDER_CONFIG_ENV, str(path))
    assert worker_main._load_cloud_provider_config().api_key == KEY


@pytest.mark.parametrize(
    "field",
    [
        "api_key", "api_base_url", "base_url", "cloud_api_key", "cloud_base_url",
        "consent", "cloud_consent", "consent_token",
    ],
)
def test_request_body_cannot_supply_a_key_endpoint_or_consent(
    client, boundary, field, worker_logs
):
    boundary.grant()
    boundary.write_config()
    response = _post(client, **{field: "attacker-controlled-value"})
    assert response.status_code == 400
    assert response.json()["detail"] == worker_main._CLIENT_SECRET_DENIAL
    # The rejected value must not be echoed in the HTTP response or logs.
    logged = "\n".join(worker_logs)
    assert "attacker-controlled-value" not in response.text
    assert "attacker-controlled-value" not in logged
    assert boundary.calls["cloud"] == []


def test_cloud_requires_active_case_consent(client, boundary, worker_logs):
    boundary.write_config()
    response = _post(client)
    assert response.status_code == 403
    assert response.json()["detail"] == worker_main._CLOUD_DENIAL
    logged = "\n".join(worker_logs)
    assert "no recorded cloud consent" in logged
    assert boundary.calls["cloud"] == []
    assert KEY not in logged and KEY not in response.text


def test_consent_is_case_scoped(client, boundary):
    boundary.write_config()
    boundary.grant(case_id=1)

    assert _post(client, case_id=1).status_code == 200
    assert _post(client, case_id=2).status_code == 403
    assert _post(client, case_id=99).status_code == 403
    assert len(boundary.calls["cloud"]) == 1

    boundary.grant(case_id=2)
    assert _post(client, case_id=2).status_code == 200
    assert len(boundary.calls["cloud"]) == 2


def test_revocation_blocks_the_next_request(client, boundary):
    boundary.write_config()
    boundary.grant()
    assert _post(client).status_code == 200

    boundary.revoke()
    response = _post(client)
    assert response.status_code == 403
    assert "attacker" not in response.text
    assert len(boundary.calls["cloud"]) == 1


@pytest.mark.parametrize(
    "change",
    [
        "inactive_actor",
        "closed_case",
        "archived_case",
        "missing_actor",
    ],
)
def test_unverifiable_consent_is_denied(client, boundary, change):
    boundary.write_config()
    if change == "inactive_actor":
        boundary.grant(actor=2)
    elif change == "closed_case":
        boundary.grant()
        boundary.update("UPDATE cases SET status = 'closed' WHERE id = 1")
    elif change == "archived_case":
        boundary.grant()
        boundary.update(
            "UPDATE cases SET archived_at = '2026-02-01T00:00:00+00:00' WHERE id = 1"
        )
    else:
        boundary.update(
            "UPDATE cases SET cloud_ai_consent_at = ?, cloud_ai_consent_by_id = 999 "
            "WHERE id = 1",
            ("2026-01-01T00:00:00+00:00",),
        )
    response = _post(client)
    assert response.status_code == 403
    assert response.json()["detail"] == worker_main._CLOUD_DENIAL
    assert boundary.calls["cloud"] == []


def test_local_only_default_and_unknown_provider_are_safe(client, boundary):
    # No consent and no provider config: local Ollama still works unchanged.
    response = _post(client, provider="ollama")
    assert response.status_code == 200
    assert response.json()["answer"] == "fake local reply"
    assert len(boundary.calls["local"]) == 1

    # Cloud fails closed even with valid consent when no trusted endpoint/key
    # was configured, rather than falling back to a caller-supplied endpoint.
    boundary.grant()
    response = _post(client)
    assert response.status_code == 403
    assert response.json()["detail"] == worker_main._CONFIG_DENIAL
    assert boundary.calls["cloud"] == []

    assert _post(client, provider="custom-endpoint").status_code == 400
    assert boundary.calls["cloud"] == [] and len(boundary.calls["local"]) == 1


@pytest.mark.parametrize(
    "base_url",
    [
        "http://cloud.example.invalid/v1",
        "https://user:password@api.example.invalid/v1",
        "https://api.example.invalid/v1?key=leaked",
        "file:///etc/passwd",
    ],
)
def test_unapproved_provider_endpoints_are_rejected(client, boundary, base_url):
    boundary.grant()
    boundary.write_config(base_url=base_url)
    response = _post(client)
    assert response.status_code == 403
    assert response.json()["detail"] == worker_main._CONFIG_DENIAL
    assert boundary.calls["cloud"] == []


def test_missing_database_denies_cloud(client, boundary, monkeypatch):
    boundary.grant()
    boundary.write_config()
    monkeypatch.setattr(worker_main, "EVIDENCE_DB_PATH", None, raising=False)
    response = _post(client)
    assert response.status_code == 403
    assert boundary.calls["cloud"] == []


def test_launch_token_is_still_required(client, boundary):
    boundary.grant()
    boundary.write_config()
    payload = {"case_id": 1, "question": "synthetic", "provider": "openai"}
    assert client.post("/generate", json=payload).status_code == 401
    assert client.post(
        "/generate", json=payload,
        headers={worker_main.WORKER_TOKEN_HEADER: "wrong-token"},
    ).status_code == 401
    assert boundary.calls["cloud"] == []


@pytest.mark.parametrize("named_connection", [False, True])
def test_fake_provider_receives_key_only_from_worker_config(
    client, boundary, monkeypatch, worker_logs, named_connection,
):
    """Real outbound call to a synthetic endpoint — no real provider contacted."""
    recorded: list[dict] = []

    class FakeProviderHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - http.server protocol name
            length = int(self.headers.get("Content-Length", "0"))
            recorded.append({
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "body": json.loads(self.rfile.read(length)),
            })
            payload = json.dumps({
                "choices": [{
                    "message": {"content": "fake provider reply"},
                    "finish_reason": "stop",
                }]
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *_args):
            return  # keep the fake provider silent

    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeProviderHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")
    # Restore the real egress helper for this one test; the endpoint is the
    # worker-configured loopback server, not anything the caller supplied.
    monkeypatch.setattr(worker_main, "call_openai_compatible", _REAL_CLOUD_CALL)
    mock_endpoint = f"http://127.0.0.1:{server.server_port}/v1"
    selection = {}
    if named_connection:
        config_path = boundary.write_config()
        document = json.loads(config_path.read_text(encoding="utf-8"))
        document["ollama"].update(
            case_chat_connection_id="nvidia-demo",
            case_chat_model="nim/synthetic-chat",
            chat_connections=[{
                "id": "nvidia-demo", "provider": "openai", "base_url": mock_endpoint,
                "api_key": _encrypted_key(), "models": [{"id": "nim/synthetic-chat"}],
            }],
        )
        config_path.write_text(json.dumps(document), encoding="utf-8")
        selection = {"case_chat_connection_id": "nvidia-demo", "model": "nim/synthetic-chat"}
    else:
        config_path = boundary.write_config(base_url=mock_endpoint)
    boundary.grant()
    try:
        if named_connection:
            mismatched = _post(client, case_chat_connection_id="nvidia-demo", model="different")
            assert mismatched.status_code == 403
            assert not recorded
        response = _post(client, case_id=1, question="synthetic question", **selection)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert response.status_code == 200, response.text
    assert response.json()["answer"] == "fake provider reply"
    assert len(recorded) == 1
    assert recorded[0]["path"] == "/v1/chat/completions"
    assert recorded[0]["authorization"] == f"Bearer {KEY}"
    sent = recorded[0]["body"]
    assert set(sent) == {"model", "messages", "temperature", "max_tokens"}
    assert sent["model"] == selection.get("model", "phi3:mini")
    assert "api_key" not in sent and "api_base_url" not in sent
    assert all(KEY not in json.dumps(turn) for turn in sent["messages"])
    assert KEY not in response.text
    assert KEY not in "\n".join(worker_logs)
    assert KEY not in config_path.read_text(encoding="utf-8")
