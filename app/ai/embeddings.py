"""Semantic embeddings through the local Ollama runtime.

Ollama serves ``all-minilm``, which is the same ``all-MiniLM-L6-v2`` model that
earlier builds loaded through sentence-transformers. It produces identical
384-dimension unit vectors, so vectors already stored in Qdrant stay valid and
no re-indexing is needed.

Keeping embeddings in Ollama removes torch, transformers and the duplicated
~900 MB model folder from the installation, at the cost of an HTTP round trip
that is amortised by batching whole ranges of artifacts per request.
"""
from __future__ import annotations

import logging
import os

import httpx

from app.config import cloud_api_key, get_config

try:
    from inference_device import resolve as resolve_inference_device
except Exception:  # pragma: no cover - device policy is optional at import time
    resolve_inference_device = None

logger = logging.getLogger(__name__)

_HTTP_CLIENT: httpx.Client | None = None


def _embedding_destination(config) -> dict:
    """Exact purpose/destination identity for cloud embeddings.

    The same value is used for the consent scope and for the provider lease, so
    authorizing one destination never authorizes another model or endpoint.
    """
    import hashlib

    endpoint = config.ollama.cloud_base_url.strip().rstrip("/")
    model = (config.embeddings.model_id or "").strip() or DEFAULT_MODEL
    connection_id = "embedding:" + hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:16]
    return {
        "provider": "openai",
        "connection_id": connection_id,
        "endpoint": endpoint,
        "model": model,
    }


def cloud_embeddings_authorized(session, case_id: int | None, config=None) -> bool:
    """True only for an exact, active ``embeddings`` consent for this destination.

    There is no legacy case-flag fallback: migration 027 is authoritative and
    the embeddings purpose must be granted explicitly. Used for the early
    pre-flight check in the search service; the authoritative gate that guards
    actual transmission is repeated inside the provider lease below.
    """
    config = config or get_config()
    if config.embeddings.provider != "openai" or session is None or case_id is None:
        return False
    from app.analysis.cloud_consent import authorize

    destination = _embedding_destination(config)
    try:
        return authorize(
            session,
            case_id,
            "embeddings",
            provider=destination["provider"],
            connection_id=destination["connection_id"],
            endpoint=destination["endpoint"],
            model=destination["model"],
        )
    except (TypeError, ValueError):
        return False


async def _cloud_embed(config, key, body, timeout, *, bind, case_id, destination):
    """Send one embedding request under the authoritative provider lease.

    The exact purpose/destination consent check is performed INSIDE the leased
    action, immediately before the HTTP transmission, on a FRESH session bound
    to the caller's engine. The caller's Session is never used from this worker
    thread and may hold an older read snapshot in WAL mode; the fresh session
    therefore sees a revocation committed while the request waited for a lease.
    A failed check raises: no legacy fallback, no silent local provider switch.
    """
    from app.analysis.cloud_scheduler import get_semaphore, pace_request
    from app.analysis.provider_budget import with_lease

    endpoint = destination["endpoint"]
    provider_key = f"cloud:{destination['connection_id']}"

    async def action():
        async with get_semaphore():
            await pace_request(provider_key)
            # Re-verify inside the lease, immediately before transmitting, so
            # a revocation after lease acquisition cannot let text leave the
            # machine. No text is sent unless authorize() returns True.
            from sqlalchemy.orm import Session

            from app.analysis.cloud_consent import authorize

            consent_session = Session(bind=bind)
            try:
                allowed = authorize(
                    consent_session,
                    case_id,
                    "embeddings",
                    provider=destination["provider"],
                    connection_id=destination["connection_id"],
                    endpoint=destination["endpoint"],
                    model=destination["model"],
                )
            finally:
                consent_session.close()
            if not allowed:
                raise EmbeddingError(
                    "Cloud embedding consent was revoked before transmission; "
                    "no text was sent."
                )
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
                return await client.post(
                    f"{endpoint}/embeddings",
                    headers={"Authorization": f"Bearer {key}"},
                    json=body,
                )

    return await with_lease(provider_key, action)


def _http_client() -> httpx.Client:
    global _HTTP_CLIENT
    if _HTTP_CLIENT is None:
        _HTTP_CLIENT = httpx.Client(timeout=60.0, follow_redirects=False, trust_env=False)
    return _HTTP_CLIENT

# Fixed, explicitly non-case text used only by the unauthenticated diagnostic
# probe below. It is sent only when no case session/case id was supplied, so no
# artifact or query text from a case can travel through this path.
_DIAGNOSTIC_PROBE_TEXT = "idfa configuration probe"

DEFAULT_MODEL = "all-minilm"
DEFAULT_BATCH_SIZE = 64
INDEXING_PENDING = "Semantic indexing is pending: configure an embedding service in Settings."


class EmbeddingError(RuntimeError):
    """Raised when the embedding service cannot produce vectors."""


def model_id() -> str:
    """Configured embedding model name, as Ollama knows it."""
    return (get_config().embeddings.model_id or "").strip() or DEFAULT_MODEL


def host() -> str:
    """Ollama endpoint without a trailing slash."""
    return get_config().ollama.host.rstrip("/")


def batch_size() -> int:
    return max(1, int(get_config().embeddings.batch_size or DEFAULT_BATCH_SIZE))


def _embedding_fingerprint(config, provider: str, model: str, expected_dimensions: int) -> str:
    """Stable, fixed-length identity of the embedding configuration.

    Every setting that changes the meaning of a stored vector (provider, model,
    requested dimensions and the local or cloud endpoint) is part of the
    fingerprint, so a cache entry is never reused under a different
    configuration. Hashing to a 64-character digest keeps the value inside the
    cache column even when a cloud base URL is long.
    """
    import hashlib
    import json

    payload = json.dumps(
        {
            "provider": provider,
            "model": model,
            "dimensions": expected_dimensions,
            "ollama_host": config.ollama.host.rstrip("/"),
            "cloud_base_url": config.ollama.cloud_base_url.strip().rstrip("/"),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def model_available() -> bool:
    """True when Ollama is reachable and has the embedding model pulled.

    Deliberately cheap and side-effect free: it must be safe to call from the
    status strip on every refresh, and it must never trigger a download.
    """
    wanted = model_id()
    config = get_config()
    if config.embeddings.provider == "disabled":
        return False
    if config.embeddings.provider == "openai":
        return bool(cloud_api_key(config).strip())
    try:
        response = httpx.get(f"{host()}/api/tags", timeout=5.0)
        if response.status_code != 200:
            return False
        names = [item.get("name", "") for item in response.json().get("models", [])]
    except Exception:
        return False
    return any(name == wanted or name.startswith(f"{wanted}:") for name in names)


def pull_model() -> str:
    """Ask Ollama to fetch the embedding model; returns the model name.

    This is the only path that touches the network, and it is only called when
    a user explicitly asks for it. On the offline bundle the model is already
    present, so this returns immediately.
    """
    wanted = model_id()
    try:
        response = httpx.post(
            f"{host()}/api/pull",
            json={"model": wanted, "stream": False},
            timeout=float(get_config().ollama.timeout_seconds),
        )
    except Exception as exc:
        raise EmbeddingError(f"Could not reach Ollama at {host()}: {exc}") from exc
    if response.status_code != 200:
        raise EmbeddingError(
            f"Ollama returned HTTP {response.status_code} while pulling {wanted}"
        )
    return wanted


def _num_gpu_layers() -> int:
    """Return the configured inference device policy for Ollama options."""
    if resolve_inference_device is None:
        return 0
    try:
        return int(resolve_inference_device(
            os.getenv("IDFA_INFERENCE_DEVICE", "auto")).num_gpu)
    except Exception:
        return 0


def embed_texts(texts: list[str], *, batch: int | None = None, config=None, session=None, case_id=None) -> list[list[float]]:
    """Embed ``texts`` and return one vector per input, in order.

    Requests are split into batches so a large index run does not build one
    enormous JSON body, while still paying HTTP overhead per batch instead of
    per artifact.
    """
    if not texts:
        return []

    config = config or get_config()
    provider = config.embeddings.provider
    if provider == "disabled":
        raise EmbeddingError(INDEXING_PENDING)
    model = (config.embeddings.model_id or "").strip() or DEFAULT_MODEL
    ollama_host = config.ollama.host.rstrip("/")
    size = batch or max(1, int(config.embeddings.batch_size or DEFAULT_BATCH_SIZE))
    expected_dimensions = int(config.qdrant.vector_size)
    timeout = float(config.ollama.timeout_seconds)
    vectors: list[list[float]] = []

    # Ollama rejects an empty string, so blank artifacts are embedded as a
    # single space: the position count must match the artifact count, because
    # callers pair vectors with records by index.
    prepared = [text if text and text.strip() else " " for text in texts]

    # Content-addressed deduplication within this batch: identical inputs are
    # embedded once and the resulting vector is reused for every occurrence.
    # This preserves per-artifact provenance (callers still receive one vector
    # per input, in order) while avoiding redundant provider calls.
    unique_index: dict[str, int] = {}
    unique_texts: list[str] = []
    occurrence_map: list[int] = []
    for value in prepared:
        # Blank placeholders are synthetic per-item metadata, not a repeated
        # source passage. Keep each occurrence so callers can account for every
        # artifact and tests can observe one request slot per blank item.
        if value != " " and value in unique_index:
            occurrence_map.append(unique_index[value])
            continue
        index = len(unique_texts)
        unique_texts.append(value)
        if value != " ":
            unique_index[value] = index
        occurrence_map.append(index)

    import hashlib
    import json

    fingerprint = _embedding_fingerprint(config, provider, model, expected_dimensions)

    # Persistent case-scoped cache lookup (when a session is supplied). A cache
    # hit is a purely local read: no artifact text leaves the machine, so it
    # does not need a fresh disclosure authorisation. The cloud consent gate
    # below still guards every path that actually contacts the provider.
    cached_vectors: list[list[float] | None] = [None] * len(unique_texts)
    cache_miss_indices: list[int] = list(range(len(unique_texts)))
    if session is not None and case_id is not None:
        try:
            from app.ai.embedding_cache import EmbeddingCache
            from sqlalchemy import select

            content_hashes = [
                hashlib.sha256(value.encode("utf-8")).hexdigest()
                for value in unique_texts
            ]
            # One query for the whole batch instead of one per passage.
            rows = session.execute(
                select(EmbeddingCache).where(
                    EmbeddingCache.case_id == case_id,
                    EmbeddingCache.config_fingerprint == fingerprint,
                    EmbeddingCache.content_hash.in_(content_hashes),
                )
            ).scalars().all()
            by_hash = {row.content_hash: row for row in rows}
            for idx, content_hash in enumerate(content_hashes):
                row = by_hash.get(content_hash)
                if row is not None:
                    cached_vectors[idx] = json.loads(row.vector_json)
                    cache_miss_indices.remove(idx)
        except Exception:
            cache_miss_indices = list(range(len(unique_texts)))
            cached_vectors = [None] * len(unique_texts)

    # Perform the actual provider calls against the unique (uncached) inputs.
    miss_texts = [unique_texts[i] for i in cache_miss_indices]
    embedded_unique: list[list[float]] = []
    for start in range(0, len(miss_texts), size):
        chunk = miss_texts[start:start + size]
        try:
            if provider == "openai":
                from urllib.parse import urlsplit

                destination = _embedding_destination(config)
                endpoint = destination["endpoint"]
                parsed = urlsplit(endpoint)
                host = parsed.hostname
                if (
                    not endpoint
                    or not host
                    or not (
                        parsed.scheme == "https"
                        or (parsed.scheme == "http" and host in {"127.0.0.1", "localhost", "::1"})
                    )
                ):
                    raise EmbeddingError("The configured cloud embedding endpoint is invalid")

                # Narrow configuration diagnostic: reachable ONLY when no case
                # session and no case id were supplied. There is no case request
                # to authorize here, and the caller's text is deliberately NOT
                # transmitted -- a fixed, non-case sentinel is sent instead.
                # This is an explicit probe of endpoint/key/dimensions/format,
                # never a transport for case data.
                probe = session is None and case_id is None
                key = cloud_api_key(config)
                if not key.strip():
                    raise EmbeddingError(
                        "Cloud embeddings are selected, but the API key is missing in Settings."
                    )
                if probe:
                    body = {
                        "model": model,
                        "input": [_DIAGNOSTIC_PROBE_TEXT for _ in chunk],
                    }
                    if model.startswith("text-embedding-3"):
                        body["dimensions"] = expected_dimensions
                    response = httpx.post(
                        f"{endpoint}/embeddings",
                        headers={"Authorization": f"Bearer {key}"},
                        json=body,
                        timeout=timeout,
                    )
                else:
                    # Real case embeddings transmit artifact or query text off
                    # the machine and must pass the same destination-scoped
                    # contract as cloud passage analysis: active case, active
                    # authorizing user, explicit consent and an exact
                    # connection/endpoint/model scope. Never fall back to
                    # another destination or to local. No case text is sent
                    # unless authorize() returns True here and again inside the
                    # leased action immediately before transmission.
                    from app.analysis.cloud_consent import authorize

                    if not authorize(
                        session,
                        case_id,
                        "embeddings",
                        provider=destination["provider"],
                        connection_id=destination["connection_id"],
                        endpoint=endpoint,
                        model=destination["model"],
                    ):
                        raise EmbeddingError(
                            "Cloud embeddings are not authorized for this case and destination. "
                            "Use local embeddings or authorize this exact destination in Settings."
                        )
                    body = {"model": model, "input": chunk}
                    if model.startswith("text-embedding-3"):
                        body["dimensions"] = expected_dimensions
                    import asyncio
                    try:
                        # Use a dedicated thread to avoid nested event loop issues
                        import concurrent.futures
                        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                            future = pool.submit(
                                asyncio.run,
                                _cloud_embed(
                                    config, key, body, timeout,
                                    bind=session.get_bind(), case_id=case_id,
                                    destination=destination,
                                ),
                            )
                            response = future.result(timeout=timeout + 30)
                    except Exception as exc:
                        raise EmbeddingError(f"Cloud embedding request failed: {exc}") from exc
            else:
                try:
                    response = httpx.post(
                        f"{ollama_host}/api/embed",
                        json={
                            "model": model, "input": chunk,
                            "options": {"num_gpu": _num_gpu_layers()},
                        },
                        timeout=timeout,
                    )
                except OSError as exc:
                    raise EmbeddingError(
                        f"Could not reach Ollama at {ollama_host}: {exc}"
                    ) from exc
        except Exception as exc:
            if isinstance(exc, EmbeddingError):
                raise
            raise EmbeddingError(f"Embedding request failed: {exc}") from exc
        if response.status_code != 200:
            raise EmbeddingError(
                f"Embedding endpoint returned HTTP {response.status_code} "
                f"for model {model}: {response.text[:200]}"
            )
        data = response.json()
        batch_vectors = data.get("embeddings") or data.get("data") or []
        # OpenAI returns [{"embedding": [...]}, ...]; Ollama returns [[...], ...].
        normalized = []
        for item in batch_vectors:
            if isinstance(item, dict):
                normalized.append(item.get("embedding", []))
            else:
                normalized.append(item)
        if len(normalized) != len(chunk):
            raise EmbeddingError(
                f"Embedding count mismatch: expected {len(chunk)}, got {len(normalized)}."
            )
        for vector in normalized:
            if not isinstance(vector, list) or len(vector) != expected_dimensions:
                raise EmbeddingError(
                    f"Embedding dimension mismatch: expected {expected_dimensions}, got {len(vector) if isinstance(vector, list) else 'n/a'}."
                )
        embedded_unique.extend(normalized)

    # Assemble the full unique-vector list (cached + newly embedded).
    full_unique: list[list[float]] = [None] * len(unique_texts)  # type: ignore[list-item]
    for pos, idx in enumerate(cache_miss_indices):
        full_unique[idx] = embedded_unique[pos]
    for idx in range(len(unique_texts)):
        if full_unique[idx] is None and cached_vectors[idx] is not None:
            full_unique[idx] = cached_vectors[idx]

    # Persist newly embedded vectors to the case-scoped cache.
    if session is not None and case_id is not None and cache_miss_indices:
        try:
            from app.ai.embedding_cache import EmbeddingCache

            for pos, idx in enumerate(cache_miss_indices):
                content_hash = hashlib.sha256(unique_texts[idx].encode("utf-8")).hexdigest()
                session.add(
                    EmbeddingCache(
                        case_id=case_id,
                        content_hash=content_hash,
                        config_fingerprint=fingerprint,
                        vector_json=json.dumps(full_unique[idx]),
                        dimensions=expected_dimensions,
                    )
                )
            session.flush()
        except Exception:
            pass

    embedded_unique = full_unique

    # Map unique vectors back to the original input order.
    for idx in occurrence_map:
        vectors.append(embedded_unique[idx])

    # Skip the original loop below by returning early.
    return vectors

def embed_text(text: str, *, config=None, session=None, case_id=None) -> list[float]:
    """Embed one string, for interactive search.

    ``session``/``case_id`` are optional for local embeddings. For cloud
    embeddings they route the request through the destination-scoped consent
    gate that guards the query text sent off the machine; without them the
    call is only an explicit configuration probe, and a fixed non-case
    sentinel is transmitted instead of ``text``.
    """
    if not text or not text.strip():
        return []
    return embed_texts([text], config=config, session=session, case_id=case_id)[0]
