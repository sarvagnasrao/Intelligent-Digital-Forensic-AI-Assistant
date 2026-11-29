"""Per-launch credential shared between the IDFA desktop side and its worker.

Only the *path* to the token file is passed in the environment; the secret is
never placed in argv, logs, config or a response. The worker reuses the same
file format and accepts this value in ``X-IDFA-Worker-Token``.
"""
from __future__ import annotations

import os
import secrets
import subprocess
from pathlib import Path

import httpx

from app.config import get_config
from app.util import procs

TOKEN_ENV = "IDFA_WORKER_TOKEN_FILE"
HEADER = "X-IDFA-Worker-Token"


def token_path() -> Path:
    return procs.run_dir() / "worker.token"


def issue_token() -> Path:
    """Create/rotate the owner-only token file and return its path."""
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(token)
    if os.name == "nt":
        user = "\\".join(part for part in (
            os.environ.get("USERDOMAIN"), os.environ.get("USERNAME")
        ) if part)
        if user:
            try:
                subprocess.run(
                    ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)"],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                )
            except (OSError, subprocess.CalledProcessError):
                # The 0600 open still restricts the file when ACL tooling is absent.
                pass
    return path


def read_token() -> str | None:
    try:
        value = token_path().read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    return value or None


def worker_headers() -> dict[str, str]:
    """Headers for sensitive worker routes; empty until a launch token exists."""
    token = read_token()
    return {HEADER: token} if token else {}


def ensure_launch_token(environment: dict[str, str]) -> dict[str, str]:
    """Add the token-file path to a worker subprocess environment."""
    environment[TOKEN_ENV] = str(issue_token())
    return environment


def verify_owned_worker(base_url: str | None = None, timeout: float = 5.0) -> bool:
    """Return True when a healthy listener is the worker launched with our token.

    A public ``/health`` alone can belong to another process on the port. An
    authenticated probe must not answer 401. Other failures are reported as
    False so callers never send case data to an unrelated listener.
    """
    url = (base_url or get_config().worker.url).rstrip("/")
    headers = worker_headers()
    if not headers:
        return False
    try:
        with httpx.Client(timeout=timeout) as client:
            if client.get(f"{url}/health").status_code != 200:
                return False
            response = client.get(f"{url}/examine/__idfa_token_probe__/progress",
                                  headers=headers)
        return response.status_code != 401
    except httpx.HTTPError:
        return False
