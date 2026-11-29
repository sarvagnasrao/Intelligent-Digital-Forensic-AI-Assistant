"""Process-local provider-aware scheduling for cloud requests."""
from __future__ import annotations

import asyncio
from typing import Any

from app.config import get_config


_GLOBAL_SEMAPHORE: asyncio.Semaphore | None = None
_GLOBAL_LIMIT = 0


def cloud_concurrency_limit() -> int:
    config = get_config()
    try:
        value = int(getattr(config.analysis, "cloud_max_concurrency", 2) or 2)
    except (TypeError, ValueError):
        value = 2
    return max(1, min(value, 8))


async def pace_request() -> None:
    """Proactive provider-aware pacing based on configured requests/minute."""
    import asyncio
    import time
    global _last_request_at
    config = get_config()
    try:
        rpm = int(getattr(config.analysis, "cloud_requests_per_minute", 0) or 0)
    except (TypeError, ValueError):
        rpm = 0
    if rpm <= 0:
        return
    minimum_interval = 60.0 / rpm
    now = time.monotonic()
    elapsed = now - _last_request_at
    if elapsed < minimum_interval:
        await asyncio.sleep(minimum_interval - elapsed)
    _last_request_at = time.monotonic()


_last_request_at = 0.0


def get_semaphore() -> asyncio.Semaphore:
    global _GLOBAL_SEMAPHORE, _GLOBAL_LIMIT
    limit = cloud_concurrency_limit()
    if _GLOBAL_SEMAPHORE is None or _GLOBAL_LIMIT != limit:
        _GLOBAL_SEMAPHORE = asyncio.Semaphore(limit)
        _GLOBAL_LIMIT = limit
    return _GLOBAL_SEMAPHORE


async def run_with_limit(coro_factory):
    sem = get_semaphore()
    async with sem:
        return await coro_factory()


def backoff_delay(attempt: int, retry_after: int | None = None) -> int:
    """Capped exponential backoff with deterministic jitter.

    Honors Retry-After when supplied; otherwise doubles from 2s up to the
    configured maximum, with jitter derived from the attempt count.
    """
    import random
    config = get_config()
    try:
        cap = int(getattr(config.analysis, "cloud_max_retry_delay", 60) or 60)
        max_attempts = int(getattr(config.analysis, "cloud_max_retries", 3) or 3)
    except (TypeError, ValueError):
        cap, max_attempts = 60, 3
    cap = max(5, min(cap, 300))
    max_attempts = max(1, min(max_attempts, 10))
    if retry_after is not None:
        return max(2, min(int(retry_after), cap))
    base = min(cap, 2 ** max(0, min(attempt, max_attempts)))
    jitter = random.randint(0, min(base // 2, 5))
    return max(2, min(base + jitter, cap))