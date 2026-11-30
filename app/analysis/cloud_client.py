"""Desktop client for the worker's consent-gated evidence analysis route."""
from __future__ import annotations

import asyncio
import hashlib
from urllib.parse import urlsplit

import httpx

from app.config import Config
from app.util.worker_auth import worker_headers

_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
_WORKER_TIMEOUT_SECONDS = 100


class CloudAnalysisError(Exception):
    """An investigator-readable failure that contains no request or reply data."""

    def __init__(self, message: str, *, retry_after_seconds: int | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


def snapshot_cloud_selection(config: Config) -> dict | None:
    """Capture the explicitly selected model and endpoint without a credential."""
    settings = config.analysis
    if not settings.cloud_enabled:
        return None

    connection_id, model = settings.cloud_connection_id, settings.cloud_model
    matches = [item for item in config.ollama.chat_connections or [] if item.id == connection_id]
    if not connection_id.strip() or len(connection_id) > 256 or len(matches) != 1:
        raise CloudAnalysisError("Choose a saved cloud connection for evidence analysis in Settings.")
    connection = matches[0]
    if not connection.enabled or connection.provider != "openai" or not connection.name.strip():
        raise CloudAnalysisError("The saved cloud evidence analysis connection is unavailable.")
    if not model.strip() or len(model) > 512 or not any(
        entry.id == model and entry.enabled for entry in connection.models
    ):
        raise CloudAnalysisError("Choose an enabled cloud evidence analysis model in Settings.")
    if not connection.api_key.strip():
        raise CloudAnalysisError("The cloud evidence analysis connection needs an API key in Settings.")

    endpoint = connection.base_url.strip().rstrip("/")
    try:
        parsed = urlsplit(endpoint)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise CloudAnalysisError("The cloud evidence analysis endpoint is invalid.") from None
    if (
        not host
        or port == 0
        or parsed.username is not None
        or "?" in endpoint
        or "#" in endpoint
        or "\\" in endpoint
        or any(char.isspace() or ord(char) < 32 for char in endpoint)
        or not (parsed.scheme == "https" or (parsed.scheme == "http" and host in _LOOPBACK))
    ):
        raise CloudAnalysisError("The cloud evidence analysis endpoint is invalid.")
    # The provider is part of the validated selection because migration 027's
    # consent scope includes it. ``connection.provider`` is checked above, so
    # carrying it forward keeps a single validated source of truth for every
    # authorization check without weakening the endpoint/model validation.
    return {
        "provider": connection.provider,
        "connection_id": connection.id,
        "connection_name": connection.name,
        "endpoint": endpoint,
        "model": model,
    }


async def submit_passage(
    config: Config, *, case_id: int, selection: dict, passage_id: str, text: str,
    task: str = "passage",
) -> str:
    """Submit one passage. A retry is a fresh request and receives a fresh consent check."""
    worker_url = config.worker.url.rstrip("/")
    try:
        worker = urlsplit(worker_url)
        host, port = worker.hostname, worker.port
    except ValueError:
        raise CloudAnalysisError("Cloud evidence analysis requires the local forensic worker.") from None
    if (
        host not in _LOOPBACK or port == 0 or worker.scheme not in {"http", "https"}
        or worker.username is not None or worker.path or "?" in worker_url or "#" in worker_url
    ):
        raise CloudAnalysisError("Cloud evidence analysis requires the local forensic worker.")

    headers = worker_headers()
    if not headers:
        raise CloudAnalysisError("Cloud evidence analysis could not authenticate the forensic worker.")

    try:
        endpoint = selection["endpoint"].strip().rstrip("/")
        endpoint_digest = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
        payload = {
            "case_id": case_id,
            "connection_id": selection["connection_id"],
            "model": selection["model"],
            "endpoint_digest": endpoint_digest,
            "passage_id": passage_id,
            "text": text,
        }
        if task != "passage":
            payload["task"] = task
    except (KeyError, TypeError, AttributeError, UnicodeError):
        raise CloudAnalysisError("The cloud evidence analysis selection is incomplete.") from None

    try:
        from app.analysis.cloud_scheduler import get_semaphore

        async with get_semaphore():
            async with asyncio.timeout(_WORKER_TIMEOUT_SECONDS):
                async with httpx.AsyncClient(
                    timeout=_WORKER_TIMEOUT_SECONDS,
                    headers=headers,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    response = await client.post(f"{worker_url}/analysis/cloud-passage", json=payload)
    except (TimeoutError, httpx.TimeoutException):
        raise CloudAnalysisError("Cloud evidence analysis timed out.") from None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        raise CloudAnalysisError("Cloud evidence analysis could not reach the forensic worker.") from None

    if response.status_code in (429, 503):
        delay = response.headers.get("Retry-After", "")
        retry_after = int(delay) if delay.isascii() and delay.isdecimal() and len(delay) <= 12 else None
        raise CloudAnalysisError(
            "The cloud provider is temporarily unavailable or rate limited.",
            retry_after_seconds=retry_after,
        )

    if response.status_code == 424:
        try:
            detail = response.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        if detail == "provider_authentication":
            raise CloudAnalysisError("The cloud provider rejected the saved API key or its permissions.")
        if detail == "provider_model_unavailable":
            raise CloudAnalysisError("The configured cloud model is unavailable or does not support chat completions.")
        raise CloudAnalysisError("The cloud provider rejected the request. Check the saved connection and model.")

    failures = {
        400: "The forensic worker rejected the cloud evidence passage request.",
        401: "Cloud evidence analysis could not authenticate the forensic worker.",
        403: "This case must authorize the current cloud evidence analysis connection and model.",
        404: "The forensic worker does not support cloud evidence analysis. Restart it with the current IDFA version.",
        409: "Cloud evidence analysis is no longer configured as selected. Check Settings.",
        504: "Cloud evidence analysis timed out.",
    }
    if response.status_code != 200:
        if response.status_code == 503:
            try:
                detail = str(response.json().get("detail") or "")
            except (ValueError, TypeError):
                detail = ""
            if "lease" in detail.casefold():
                raise CloudAnalysisError(f"Cloud request stopped: {detail}")
        raise CloudAnalysisError(failures.get(response.status_code, "Cloud evidence analysis failed."))

    try:
        reply = response.json()["reply"]
    except (ValueError, TypeError, KeyError):
        raise CloudAnalysisError("Cloud evidence analysis returned an invalid response.") from None
    if not isinstance(reply, str) or not reply.strip():
        raise CloudAnalysisError("Cloud evidence analysis returned no model reply.")
    return reply
