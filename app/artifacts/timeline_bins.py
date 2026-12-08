"""Count file times into equal bins for the time spine."""
from __future__ import annotations

from datetime import datetime, timedelta

_LADDER = (
    timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15), timedelta(hours=1),
    timedelta(hours=6), timedelta(days=1), timedelta(days=7), timedelta(days=30),
    timedelta(days=91), timedelta(days=365), timedelta(days=3650),
)


def build_bins(times: list[datetime], max_bins: int) -> list[tuple[datetime, datetime, int]]:
    """Contiguous (start, end, count) bins over local times, at most ``max_bins``.

    ``end`` is the next bin's start. Edges fall on whole widths of local time,
    so day bins start at local midnight.
    """
    if not times or max_bins < 1:
        return []
    first, last = min(times), max(times)
    origin = datetime(1, 1, 1, tzinfo=first.tzinfo)
    latest = datetime.max.replace(tzinfo=first.tzinfo)
    width = next(
        (w for w in _LADDER if (last - origin) // w - (first - origin) // w < max_bins), None
    )
    if width is None:
        # Wider than the ladder (corrupt dates, very little room): split evenly.
        origin, width = first, (last - first) // max_bins + timedelta(seconds=1)
    low = (first - origin) // width
    counts = [0] * ((last - origin) // width - low + 1)
    for value in times:
        counts[(value - origin) // width - low] += 1

    def edge(index: int) -> datetime:
        offset = (low + index) * width
        return latest if offset > latest - origin else origin + offset

    return [(edge(i), edge(i + 1), count) for i, count in enumerate(counts)]
