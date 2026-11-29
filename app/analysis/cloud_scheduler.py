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