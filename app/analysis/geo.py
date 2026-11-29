"""Conservative extraction of explicitly labelled decimal coordinates."""
from __future__ import annotations

import re


_COORDINATES = re.compile(
    r"\b(?:latitude|lat)\s*[:=]\s*(?P<lat>[+-]?\d{1,3}(?:\.\d+)?)"
    r"\s*[,;]\s*(?:longitude|lon|lng)\s*[:=]\s*"
    r"(?P<lon>[+-]?\d{1,3}(?:\.\d+)?)(?![\d.])",
    re.IGNORECASE,
)


def extract_coordinates(text: str, limit: int = 100):
    """Yield coordinates and character spans in the supplied extracted text.

    Only labelled latitude followed by labelled longitude is accepted; a match
    is a lead, not proof that a person or device was at that location.
    """
    count = 0
    for match in _COORDINATES.finditer(text):
        lat, lon = float(match.group("lat")), float(match.group("lon"))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        yield lat, lon, match.start(), match.end(), match.group()
        count += 1
        if count >= limit:
            break
