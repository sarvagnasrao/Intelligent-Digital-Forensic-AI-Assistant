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


def extract_exif_gps(text: str, limit: int = 100):
    """Parse GPS coordinates from worker EXIF output lines.

    Worker EXIF extraction emits ``[GPS]`` sections with ``GPSLatitude`` /
    ``GPSLongitude`` keys. These are recorded EXIF metadata (exact coordinates
    as recorded by the camera), distinct from text-reported coordinates.
    """
    import re
    lat = lon = None
    results = []
    for line in text.splitlines():
        if line.strip() == "[GPS]":
            lat = lon = None
            continue
        m = re.match(r"\s*GPSLatitude(?:Ref)?\s*:\s*(.+)", line, re.IGNORECASE)
        if m:
            lat = m.group(1).strip()
        m = re.match(r"\s*GPSLongitude(?:Ref)?\s*:\s*(.+)", line, re.IGNORECASE)
        if m:
            lon = m.group(1).strip()
        if lat and lon:
            try:
                lat_f, lon_f = float(lat), float(lon)
                if -90 <= lat_f <= 90 and -180 <= lon_f <= 180:
                    results.append((lat_f, lon_f, "exact"))
                    if len(results) >= limit:
                        break
            except ValueError:
                pass
            lat = lon = None
    return results


def extract_public_ips(text: str, limit: int = 100):
    """Find public IP addresses in text, excluding private/reserved ranges."""
    import ipaddress
    import re
    found = []
    for m in re.finditer(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
        try:
            ip = ipaddress.ip_address(m.group())
        except ValueError:
            continue
        if ip.is_global:
            found.append(str(ip))
            if len(found) >= limit:
                break
    return found


def lookup_ip_geo(ip: str, db_path: str | None = None):
    """Approximate IP geolocation via a local GeoIP2 database, if available.

    Returns ``(lat, lon, accuracy_label)`` or None. Never performs network I/O.
    """
    if not db_path:
        return None
    try:
        import geoip2.database  # type: ignore
    except Exception:
        return None
    try:
        with geoip2.database.Reader(db_path) as reader:
            response = reader.city(ip)
            if response.location.latitude is not None and response.location.longitude is not None:
                city = response.city.name or response.subdivisions.most_specific.name or "region"
                return (response.location.latitude, response.location.longitude, f"approx:{city}")
    except Exception:
        return None
    return None
