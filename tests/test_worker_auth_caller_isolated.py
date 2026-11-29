"""Lead-side credential plumbing for P01-01 (no worker or real data needed)."""
from pathlib import Path


def test_issue_token_and_headers_use_isolated_run_dir(tmp_path, monkeypatch):
    from app.util import procs, worker_auth

    monkeypatch.setenv("IDFA_RUN_DIR", str(tmp_path / "run"))
    path = worker_auth.issue_token()
    assert path == procs.run_dir() / "worker.token"
    value = path.read_text(encoding="ascii").strip()
    assert len(value) >= 32
    assert worker_auth.read_token() == value
    assert worker_auth.worker_headers() == {"X-IDFA-Worker-Token": value}
    assert worker_auth.TOKEN_ENV not in worker_auth.worker_headers()


def test_environment_carries_only_the_token_path(tmp_path, monkeypatch):
    from app.util import worker_auth

    monkeypatch.setenv("IDFA_RUN_DIR", str(tmp_path / "run"))
    env = worker_auth.ensure_launch_token({})
    token_path = Path(env[worker_auth.TOKEN_ENV])
    assert token_path.is_file()
    secret = token_path.read_text(encoding="ascii").strip()
    assert secret not in env.values()


def test_verify_owned_worker_rejects_unauthenticated_or_unknown_listener(monkeypatch):
    from app.util import worker_auth

    monkeypatch.setattr(worker_auth, "worker_headers", lambda: {})
    assert worker_auth.verify_owned_worker("http://127.0.0.1:9") is False
