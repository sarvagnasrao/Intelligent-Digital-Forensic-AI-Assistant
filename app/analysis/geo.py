"""Local-only geographic evidence helpers.

Every parser and lookup in this module is deterministic and offline: no HTTP
request, map tile, cloud geolocation service or download is performed. A
coordinate recovered here is a *lead*, never proof that a person or device was
at that place. Exactness describes how the value was recorded (a device GPS
fix), not the truth of a location claim.

The four legacy helpers (``extract_coordinates``, ``extract_exif_gps``,
``extract_public_ips``, ``lookup_ip_geo``) keep their original signatures and
are thin adapters over the richer functions below so existing callers do not
break. The richer functions return dataclasses with provenance and explicit
status/reason fields instead of silently returning ``None``.
"""
from __future__ import annotations

import ipaddress
import math
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

# Bounded work: a text scan, a point list or a directory enumeration can never
# grow without limit, whatever the caller passes.
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
DEFAULT_ASSET_LIMIT = 8
MAX_ASSET_LIMIT = 50
MAX_QUOTE_CHARS = 400
PAIR_WINDOW_CHARS = 160
MAX_MAP_ASSET_BYTES = 64 * 1024 * 1024
MAX_MAP_ASSETS_SCANNED = 200
MAP_ASSET_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")

EXACT_KINDS = frozenset({"exact"})
APPROXIMATE_KINDS = frozenset({"text", "ip_approx"})
KNOWN_KINDS = EXACT_KINDS | APPROXIMATE_KINDS

_IMAGE_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".bmp": (b"BM",),
    ".gif": (b"GIF87a", b"GIF89a"),
}


def _clamp_limit(limit: int | None, default: int = DEFAULT_LIMIT) -> int:
    """Coerce a caller limit into ``[0, MAX_LIMIT]`` without raising."""
    try:
        value = int(limit)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        value = default
    return min(max(value, 0), MAX_LIMIT)


def accuracy_for_kind(kind: str) -> str:
    """Classify a point kind as ``exact``, ``approximate`` or ``unknown``."""
    key = (kind or "").strip().lower()
    if key in EXACT_KINDS:
        return "exact"
    if key in APPROXIMATE_KINDS:
        return "approximate"
    return "unknown"


def is_exact(kind: str) -> bool:
    """True only for a kind that records an exact (device/GPS) fix."""
    return accuracy_for_kind(kind) == "exact"


@dataclass(frozen=True)
class GeoPoint:
    """One bounded geographic observation with source provenance.

    ``start``/``end`` are zero-based character offsets in the supplied text
    (``end`` exclusive) for text-derived points; they are ``-1`` for structured
    EXIF/IP records, which have no extracted-text span. ``quote`` is the
    literal source text for text points or the raw record for other sources.
    """

    latitude: float
    longitude: float
    kind: str
    source: str
    accuracy: str = "approximate"
    quote: str = ""
    start: int = -1
    end: int = -1
    detail: str = ""
    label: str = ""

    def legacy(self) -> tuple[float, float, str]:
        """Return the ``(lat, lon, kind)`` tuple used by older callers."""
        return (self.latitude, self.longitude, self.kind)

    def is_exact(self) -> bool:
        return is_exact(self.kind) and self.accuracy == "exact"

    def describe(self) -> str:
        """Human-readable provenance for the table/detail pane."""
        where = (
            f"extracted-text offsets {self.start}-{self.end}"
            if self.start >= 0
            else "no extracted-text offsets (structured record)"
        )
        return (
            f"Coordinates: {self.latitude}, {self.longitude}\n"
            f"Kind: {self.kind} ({self.accuracy})\n"
            f"Source: {self.source} ({where})\n"
            f"Provenance: {self.detail}\n"
            f"Raw: {self.quote or 'not applicable'}\n"
            "Geographic points are leads and are not proof of presence."
        )


def _make_point(
    latitude: object,
    longitude: object,
    kind: str,
    source: str,
    *,
    quote: str = "",
    start: int = -1,
    end: int = -1,
    detail: str = "",
    label: str = "",
) -> GeoPoint | None:
    """Build a GeoPoint, rejecting non-finite or out-of-range coordinates."""
    try:
        lat, lon = float(latitude), float(longitude)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return GeoPoint(
        latitude=lat,
        longitude=lon,
        kind=kind,
        source=source,
        accuracy=accuracy_for_kind(kind),
        quote=quote[:MAX_QUOTE_CHARS],
        start=start,
        end=end,
        detail=detail,
        label=label,
    )


# ---------------------------------------------------------------------------
# Coordinate value parsing (decimal, rational, DMS tuple, DMS text)
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?")
_DMS_SYMBOL_RE = re.compile(r"[°d'′\"″]")


def _parse_scalar(token: str) -> float | None:
    """Parse ``51.5``, ``-0.12`` or ``103/2`` without raising."""
    text = (token or "").strip()
    if not text:
        return None
    if "/" in text:
        numerator, _, denominator = text.partition("/")
        try:
            denominator_value = float(denominator)
            if denominator_value == 0:
                return None
            return float(numerator) / denominator_value
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def _value_from_tokens(tokens: list[str]) -> tuple[float | None, str]:
    values = [value for value in (_parse_scalar(token) for token in tokens) if value is not None]
    if not values:
        return None, ""
    if len(values) == 1:
        return values[0], "decimal_or_rational"
    if len(values) == 2:
        return values[0] + values[1] / 60.0, "dms"
    return values[0] + values[1] / 60.0 + values[2] / 3600.0, "dms"


def _parse_coordinate_value(raw: str) -> tuple[float | None, str]:
    """Return ``(decimal_degrees, format_label)`` from a recorded value."""
    text = (raw or "").strip()
    tokens = _NUMBER_RE.findall(text)
    if not tokens:
        return None, ""
    if _DMS_SYMBOL_RE.search(text):
        value, label = _value_from_tokens(tokens[:3])
        return value, ("dms_text" if value is not None else "")
    if text.startswith(("(", "[")) and len(tokens) > 1:
        value, _ = _value_from_tokens(tokens[:3])
        return value, ("dms_tuple" if value is not None else "")
    if len(tokens) == 1 and re.fullmatch(r"\s*[+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?\s*", text):
        value = _parse_scalar(tokens[0])
        return value, ("rational" if "/" in tokens[0] else "decimal")
    value, label = _value_from_tokens(tokens[:3])
    return value, label


def _hemisphere_sign(text: str, axis: str) -> int | None:
    """Read N/S or E/W from a ref field or a value; ``None`` means absent."""
    source = text or ""
    match = re.search(r"(?<![A-Za-z])([NSEWnsew])(?![A-Za-z])", source)
    if match is None:
        match = re.search(r"\b(NORTH|SOUTH|EAST|WEST)\b", source, re.IGNORECASE)
    if match is None:
        match = re.match(r"\s*([NSEWnsew])", source)
    if match is None:
        return None
    letter = match.group(1)[0].upper()
    if axis == "lat":
        if letter == "S":
            return -1
        return 1 if letter == "N" else None
    if letter == "W":
        return -1
    return 1 if letter == "E" else None


def _apply_hemisphere(value: float, text: str, axis: str) -> float:
    sign = _hemisphere_sign(text, axis)
    return abs(value) * sign if sign is not None else value


# ---------------------------------------------------------------------------
# EXIF GPS (worker emits [GPS] sections of raw EXIF tag strings)
# ---------------------------------------------------------------------------

_GPS_LINE_RE = re.compile(
    r"^\s*(GPSLatitudeRef|GPSLongitudeRef|GPSLatitude|GPSLongitude)\s*[:=]\s*(.*)$",
    re.IGNORECASE,
)


def parse_exif_gps(text: str, limit: int = DEFAULT_LIMIT) -> list[GeoPoint]:
    """Parse worker EXIF ``[GPS]`` sections into exact points with provenance.

    Handles the formats the worker can emit via ``str(EXIFValue)``: decimal
    degrees, ``a/b`` rationals, DMS tuples such as ``(51.0, 30.0, 0.0)`` and
    DMS strings with degree/minute/second symbols. ``GPSLatitudeRef`` /
    ``GPSLongitudeRef`` (N/S, E/W) set the hemisphere; magnitudes are never
    silently paired with a ref from a different section or point.
    """
    limit = _clamp_limit(limit)
    if limit == 0 or not isinstance(text, str) or not text:
        return []
    points: list[GeoPoint] = []
    section = 0
    have_section = False
    section_start = 0
    section_first_line = 0
    lat_raw = lon_raw = lat_ref = lon_ref = ""
    offset = 0

    for line_number, line in enumerate(text.splitlines(keepends=True), start=1):
        if line.strip() == "[GPS]":
            section += 1
            have_section = True
            section_start = offset
            section_first_line = line_number
            lat_raw = lon_raw = lat_ref = lon_ref = ""
            offset += len(line)
            continue
        match = _GPS_LINE_RE.match(line)
        if match is None:
            offset += len(line)
            continue
        if not have_section:
            section += 1
            have_section = True
            section_start = offset
            section_first_line = line_number
        key = match.group(1).lower()
        value = match.group(2).strip()
        if key == "gpslatituderef":
            lat_ref = value
        elif key == "gpslongituderef":
            lon_ref = value
        elif key == "gpslatitude":
            lat_raw = value
        elif key == "gpslongitude":
            lon_raw = value

        if lat_raw and lon_raw:
            end = offset + len(line)
            lat_value, lat_format = _parse_coordinate_value(lat_raw)
            lon_value, lon_format = _parse_coordinate_value(lon_raw)
            if lat_value is not None and lon_value is not None:
                lat_value = _apply_hemisphere(lat_value, lat_ref or lat_raw, "lat")
                lon_value = _apply_hemisphere(lon_value, lon_ref or lon_raw, "lon")
                quote = text[section_start:end]
                detail = (
                    f"source=EXIF [GPS] section {section}, lines "
                    f"{section_first_line}-{line_number}; "
                    f"GPSLatitudeRef={lat_ref or 'absent'}; "
                    f"GPSLongitudeRef={lon_ref or 'absent'}; "
                    f"GPSLatitude={lat_raw!r} ({lat_format}); "
                    f"GPSLongitude={lon_raw!r} ({lon_format})"
                )
                point = _make_point(
                    lat_value, lon_value, "exact", "exif",
                    quote=quote, start=section_start, end=end, detail=detail,
                    label=f"EXIF GPS fix ({lat_format}/{lon_format})",
                )
                if point is not None:
                    points.append(point)
                    if len(points) >= limit:
                        break
            # Clear the pair whether or not it parsed: two invalid values must
            # never be carried forward and paired with the next valid value.
            lat_raw = lon_raw = ""
        offset += len(line)
    return points


def extract_exif_gps(text: str, limit: int = DEFAULT_LIMIT) -> list[tuple[float, float, str]]:
    """Legacy adapter: ``[(latitude, longitude, 'exact'), ...]``."""
    return [point.legacy() for point in parse_exif_gps(text, limit)]


# ---------------------------------------------------------------------------
# Structured text coordinates (labelled values, either axis order, DMS)
# ---------------------------------------------------------------------------

_LABEL_VALUE_RE = re.compile(
    r'(?P<label>"?\b(?:latitude|longitude|lng|long|lat|lon)\b"?)'
    r"\s*[:=]\s*"
    r"(?P<value>[+-]?\d[\d°d'′\"″msewMSEW./\s]{0,40})",
    re.IGNORECASE,
)
_COORD_PREFIX_RE = re.compile(
    r"^[+-]?\d+(?:\.\d+)?"
    r"(?:\s*[°d]\s*\d+(?:\.\d+)?"
    r"(?:\s*['′m]\s*\d+(?:\.\d+)?\s*[\"″s]?)?)?"
    r"(?:\s*[NSEWnsew])?"
)


@dataclass(frozen=True)
class _CoordinateToken:
    axis: str
    value: float
    fmt: str
    start: int
    end: int
    raw: str


def _text_tokens(text: str) -> list[_CoordinateToken]:
    tokens: list[_CoordinateToken] = []
    for match in _LABEL_VALUE_RE.finditer(text):
        label = match.group("label").strip('"\'').lower()
        axis = "lat" if label in ("latitude", "lat") else "lon"
        prefix = _COORD_PREFIX_RE.match(match.group("value"))
        if prefix is None:
            continue
        raw = prefix.group().strip()
        value, fmt = _parse_coordinate_value(raw)
        if value is None:
            continue
        value = _apply_hemisphere(value, raw, axis)
        tokens.append(
            _CoordinateToken(axis, value, fmt, match.start("value"),
                             match.start("value") + prefix.end(), raw)
        )
    return tokens


def parse_text_coordinates(text: str, limit: int = DEFAULT_LIMIT) -> list[GeoPoint]:
    """Parse explicitly labelled latitude/longitude pairs from extracted text.

    Both ``latitude: ..., longitude: ...`` and the reversed order are accepted,
    as are quoted JSON keys and DMS/hemisphere values. An unlabelled number
    pair is deliberately ignored: a lead needs an explicit label to be
    attributable to the artifact text.
    """
    limit = _clamp_limit(limit)
    if limit == 0 or not isinstance(text, str) or not text:
        return []
    points: list[GeoPoint] = []
    pending_lat: _CoordinateToken | None = None
    pending_lon: _CoordinateToken | None = None

    def emit(first: _CoordinateToken, second: _CoordinateToken) -> GeoPoint | None:
        lat_token, lon_token = (first, second) if first.axis == "lat" else (second, first)
        start, end = min(first.start, second.start), max(first.end, second.end)
        quote = text[start:end]
        detail = (
            "source=labelled text coordinate; "
            f"latitude={lat_token.raw!r} ({lat_token.fmt}); "
            f"longitude={lon_token.raw!r} ({lon_token.fmt})"
        )
        return _make_point(
            lat_token.value, lon_token.value, "text", "text",
            quote=quote, start=start, end=end, detail=detail,
            label="labelled text coordinate",
        )

    for token in _text_tokens(text):
        if token.axis == "lat":
            if pending_lon is not None and token.start - pending_lon.end <= PAIR_WINDOW_CHARS:
                point = emit(pending_lon, token)
                if point is not None:
                    points.append(point)
                pending_lat = pending_lon = None
            else:
                pending_lat, pending_lon = token, None
        else:
            if pending_lat is not None and token.start - pending_lat.end <= PAIR_WINDOW_CHARS:
                point = emit(pending_lat, token)
                if point is not None:
                    points.append(point)
                pending_lat = pending_lon = None
            else:
                pending_lon, pending_lat = token, None
        if len(points) >= limit:
            break
    return points


def extract_coordinates(text: str, limit: int = DEFAULT_LIMIT):
    """Yield labelled coordinate leads as ``(lat, lon, start, end, quote)``.

    Legacy generator kept for the existing UI caller. The quote is the literal
    matched text and the offsets are zero-based with an exclusive end.
    """
    for point in parse_text_coordinates(text, limit):
        yield point.latitude, point.longitude, point.start, point.end, point.quote


# ---------------------------------------------------------------------------
# Public IP discovery and local-only GeoIP2 lookup
# ---------------------------------------------------------------------------

_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


@dataclass(frozen=True)
class IpObservation:
    """An IP found in text, with its scope and character offsets."""

    address: str
    scope: str  # global | private | loopback | link_local | multicast | unspecified | reserved | non_global | invalid
    start: int = -1
    end: int = -1


def classify_ip_address(raw: str) -> IpObservation:
    """Classify an address without any network call or external database."""
    text = (raw or "").strip()
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return IpObservation(text, "invalid")
    if not address.is_global:
        if address.is_private:
            scope = "private"
        elif address.is_loopback:
            scope = "loopback"
        elif address.is_link_local:
            scope = "link_local"
        elif address.is_multicast:
            scope = "multicast"
        elif address.is_unspecified:
            scope = "unspecified"
        elif address.is_reserved:
            scope = "reserved"
        else:
            scope = "non_global"
    else:
        scope = "global"
    return IpObservation(str(address), scope)


def extract_ip_observations(text: str, limit: int = DEFAULT_LIMIT) -> list[IpObservation]:
    """Find IPv4 literals with spans and scopes, including skipped ones."""
    limit = _clamp_limit(limit)
    if limit == 0 or not isinstance(text, str) or not text:
        return []
    results: list[IpObservation] = []
    for match in _IPV4_RE.finditer(text):
        observation = classify_ip_address(match.group())
        results.append(
            IpObservation(observation.address, observation.scope, match.start(), match.end())
        )
        if len(results) >= limit:
            break
    return results


def extract_public_ips(text: str, limit: int = DEFAULT_LIMIT) -> list[str]:
    """Legacy adapter: unique globally routable IPv4 strings, first seen first."""
    limit = _clamp_limit(limit)
    if limit == 0:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for observation in extract_ip_observations(text, MAX_LIMIT):
        if observation.scope != "global" or observation.address in seen:
            continue
        seen.add(observation.address)
        found.append(observation.address)
        if len(found) >= limit:
            break
    return found


@dataclass(frozen=True)
class GeoIpAvailability:
    """Truthful state of the configured *local* GeoIP database."""

    available: bool
    state: str  # available | not_configured | unsupported_path | missing_database | dependency_unavailable | database_error
    reason: str
    database_path: str = ""
    database_date: str = ""

    def describe(self) -> str:
        return f"GeoIP: {self.state} — {self.reason}"


@dataclass(frozen=True)
class GeoIpResult:
    """Outcome of one local GeoIP lookup; ``point`` is set only on success.

    ``database_available`` describes the configured DB; ``found`` describes
    this particular address. They are deliberately separate: an available
    database can still have no record for an address (``unmapped``).
    """

    ip: str
    database_available: bool
    state: str  # found | unmapped | non_global_ip | lookup_error | (see GeoIpAvailability)
    reason: str
    point: GeoPoint | None = None
    city: str = ""
    database_date: str = ""
    database_path: str = ""

    @property
    def found(self) -> bool:
        return self.point is not None


def _local_path(raw: object) -> tuple[Path | None, str, str]:
    """Validate that a configured resource is a local path, never a URL."""
    text = "" if raw is None else str(raw).strip()
    if not text:
        return None, "not_configured", (
            "No local GeoIP database is configured (analysis.geoip_db_path); "
            "IP geolocation is unavailable and no network lookup is performed."
        )
    lowered = text.lower()
    if "://" in text or lowered.startswith(("http:", "https:", "ftp:", "file:", "data:")):
        return None, "unsupported_path", (
            "The configured GeoIP path is a URI, not a local file path; "
            "no network resource is used."
        )
    try:
        path = Path(os.path.expanduser(text))
        is_file = path.is_file()
    except (OSError, ValueError) as exc:
        return None, "missing_database", (
            f"The configured local GeoIP path could not be checked ({type(exc).__name__})."
        )
    if not is_file:
        return None, "missing_database", (
            f"The configured local GeoIP database is not a file: {text}"
        )
    return path, "", ""


def geoip_availability(db_path: str | None = None) -> GeoIpAvailability:
    """Report whether the configured local GeoIP2 database can be used.

    A blank path, a missing file, a missing ``geoip2`` package and an
    unreadable database are four distinct states; none triggers a download or
    a remote lookup.
    """
    path, state, reason = _local_path(db_path)
    if path is None:
        return GeoIpAvailability(False, state, reason)
    try:
        import geoip2.database  # type: ignore
    except Exception as exc:
        return GeoIpAvailability(
            False, "dependency_unavailable",
            f"geoip2 is not installed ({type(exc).__name__}); IP geolocation is unavailable.",
            str(path),
        )
    try:
        with geoip2.database.Reader(str(path)) as reader:
            metadata = reader.metadata()
            build_date = getattr(metadata, "build_date", None)
            database_date = build_date.isoformat() if hasattr(build_date, "isoformat") else ""
    except Exception as exc:
        return GeoIpAvailability(
            False, "database_error",
            f"The local GeoIP database could not be read ({type(exc).__name__}).",
            str(path),
        )
    return GeoIpAvailability(
        True, "available",
        "Local GeoIP2 database is configured and readable; results are approximate regions only.",
        str(path), database_date,
    )


def lookup_ip_geo_detailed(ip: str, db_path: str | None = None) -> GeoIpResult:
    """Geolocate an IP with the configured local GeoIP2 DB only.

    Private, reserved, invalid and unmapped addresses return a structured
    reason instead of ``None``; an absent database or dependency is reported
    explicitly. No precise-person-location claim is made: the returned point
    is always ``ip_approx``.
    """
    observation = classify_ip_address(ip)
    if observation.scope != "global":
        return GeoIpResult(
            observation.address, False, "non_global_ip",
            f"IP address is {observation.scope}; no geolocation is attempted and "
            "the local database was not consulted for private, reserved or invalid addresses.",
        )
    availability = geoip_availability(db_path)
    if not availability.available:
        return GeoIpResult(
            observation.address, False, availability.state, availability.reason,
            database_date=availability.database_date,
            database_path=availability.database_path,
        )
    try:
        import geoip2.database  # type: ignore

        with geoip2.database.Reader(availability.database_path) as reader:
            response = reader.city(observation.address)
        location = response.location
        latitude, longitude = location.latitude, location.longitude
    except Exception as exc:
        return GeoIpResult(
            observation.address, True, "lookup_error",
            f"GeoIP lookup failed ({type(exc).__name__}); no external service was contacted.",
            database_date=availability.database_date,
            database_path=availability.database_path,
        )
    if latitude is None or longitude is None:
        return GeoIpResult(
            observation.address, True, "unmapped",
            "The local GeoIP database has no location record for this address.",
            database_date=availability.database_date,
            database_path=availability.database_path,
        )
    try:
        city = (
            response.city.name
            or response.subdivisions.most_specific.name
            or response.country.name
            or "region"
        )
    except Exception:
        city = "region"
    try:
        radius = location.accuracy_radius
    except Exception:
        radius = None
    radius_text = str(radius) if radius is not None else "unknown"
    date_text = availability.database_date or "unknown"
    detail = (
        f"source=local GeoIP2 database; ip={observation.address}; city={city}; "
        f"accuracy_radius_km={radius_text}; database_date={date_text}; "
        "classification=approximate region, not an exact location"
    )
    point = _make_point(
        latitude, longitude, "ip_approx", "geoip",
        quote=observation.address, detail=detail,
        label=f"{observation.address} -> {city} (approximate)",
    )
    if point is None:
        return GeoIpResult(
            observation.address, True, "unmapped",
            "The local GeoIP database returned an out-of-range location.",
            database_date=availability.database_date,
            database_path=availability.database_path,
        )
    return GeoIpResult(
        observation.address, True, "found",
        "Approximate location from the configured local GeoIP2 database.",
        point=point, city=city, database_date=availability.database_date,
        database_path=availability.database_path,
    )


def lookup_ip_geo(ip: str, db_path: str | None = None) -> tuple[float, float, str] | None:
    """Legacy adapter: ``(lat, lon, 'approx:<city>')`` or ``None``."""
    result = lookup_ip_geo_detailed(ip, db_path)
    if result.point is None:
        return None
    return (result.point.latitude, result.point.longitude, f"approx:{result.city or 'region'}")


# ---------------------------------------------------------------------------
# Geographic filtering helpers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BoundingBox:
    """Inclusive north/south/east/west bounds; west > east crosses the dateline."""

    north: float
    south: float
    east: float
    west: float

    def contains(self, latitude: float, longitude: float) -> bool:
        if not (-90.0 <= self.south <= self.north <= 90.0):
            return False
        if not (-180.0 <= self.east <= 180.0 and -180.0 <= self.west <= 180.0):
            return False
        try:
            lat, lon = float(latitude), float(longitude)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return False
        if not (self.south <= lat <= self.north):
            return False
        if self.west <= self.east:
            return self.west <= lon <= self.east
        return lon >= self.west or lon <= self.east


def make_bounding_box(north: float, south: float, east: float, west: float) -> BoundingBox:
    """Validate and build a BoundingBox; raises ValueError for bad bounds."""
    box = BoundingBox(float(north), float(south), float(east), float(west))
    if not (-90.0 <= box.south <= box.north <= 90.0):
        raise ValueError("south must be between -90 and north, north at most 90")
    if not (-180.0 <= box.east <= 180.0 and -180.0 <= box.west <= 180.0):
        raise ValueError("east and west must be between -180 and 180")
    return box


def in_bounds(latitude: float, longitude: float, bbox: BoundingBox | None = None) -> bool:
    """True for a finite, valid coordinate inside ``bbox`` (or anywhere)."""
    try:
        lat, lon = float(latitude), float(longitude)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return False
    return True if bbox is None else bbox.contains(lat, lon)


def haversine_km(latitude1: float, longitude1: float, latitude2: float, longitude2: float) -> float:
    """Great-circle distance in kilometres; 0.0 for invalid inputs."""
    try:
        lat1, lon1, lat2, lon2 = (
            float(latitude1), float(longitude1), float(latitude2), float(longitude2)  # type: ignore[arg-type]
        )
    except (TypeError, ValueError):
        return 0.0
    if not all(-90.0 <= lat <= 90.0 for lat in (lat1, lat2)):
        return 0.0
    if not all(-180.0 <= lon <= 180.0 for lon in (lon1, lon2)):
        return 0.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    return 2.0 * 6371.0088 * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def within_radius_km(
    latitude: float, longitude: float,
    center_latitude: float, center_longitude: float,
    radius_km: float,
) -> bool:
    """True when a point lies within ``radius_km`` of a centre."""
    try:
        radius = float(radius_km)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if radius < 0:
        return False
    return haversine_km(latitude, longitude, center_latitude, center_longitude) <= radius


def _coerce_point(value: object) -> GeoPoint | None:
    if isinstance(value, GeoPoint):
        return value
    try:
        lat, lon, kind = value[0], value[1], value[2]  # type: ignore[index]
    except (TypeError, IndexError, KeyError):
        return None
    return _make_point(lat, lon, str(kind), "unknown")


def filter_geo_points(
    points: Iterable[object],
    *,
    kinds: Iterable[str] | None = None,
    bbox: BoundingBox | None = None,
    limit: int = DEFAULT_LIMIT,
) -> list[GeoPoint]:
    """Bounded filter by kind and bounding box; accepts GeoPoint or (lat,lon,kind)."""
    limit = _clamp_limit(limit)
    if limit == 0:
        return []
    wanted = {str(kind).strip().lower() for kind in kinds} if kinds is not None else None
    results: list[GeoPoint] = []
    for value in points or ():
        point = _coerce_point(value)
        if point is None or (wanted is not None and point.kind not in wanted):
            continue
        if not in_bounds(point.latitude, point.longitude, bbox):
            continue
        results.append(point)
        if len(results) >= limit:
            break
    return results


def filter_points_by_radius(
    points: Iterable[object],
    center_latitude: float,
    center_longitude: float,
    radius_km: float,
    limit: int = DEFAULT_LIMIT,
) -> list[GeoPoint]:
    """Bounded filter by great-circle distance from a centre."""
    limit = _clamp_limit(limit)
    if limit == 0:
        return []
    results: list[GeoPoint] = []
    for value in points or ():
        point = _coerce_point(value)
        if point is None:
            continue
        if not within_radius_km(
            point.latitude, point.longitude, center_latitude, center_longitude, radius_km
        ):
            continue
        results.append(point)
        if len(results) >= limit:
            break
    return results


# ---------------------------------------------------------------------------
# Offline map assets (local filesystem only; no tiles, APIs or downloads)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MapAsset:
    """A local image file whose header was checked before a renderer loads it."""

    path: str
    name: str
    extension: str
    size_bytes: int = 0
    signature_ok: bool = False
    reason: str = ""

    def describe(self) -> str:
        return f"{self.name} ({self.size_bytes:,} bytes): {self.reason}"


@dataclass(frozen=True)
class MapAssetStatus:
    """Discovery result. Rendering is the UI canvas's job, never this module's.

    Pass the canvas ``load_basemap`` result to ``describe(loaded=...)`` so the
    status text states whether a basemap is actually displayed.
    """

    directory: str
    state: str  # not_configured | unsupported_path | directory_missing | scan_error | empty | no_supported_assets | invalid_assets | available
    reason: str
    assets: tuple[MapAsset, ...] = ()
    selected: MapAsset | None = None
    scanned: int = 0
    truncated: bool = False

    def describe(self, loaded: bool | None = None) -> str:
        return describe_map_status(self, loaded)


def _has_uri_scheme(path: str) -> bool:
    lowered = path.strip().lower()
    return "://" in lowered or lowered.startswith(("http:", "https:", "ftp:", "file:", "data:"))


def inspect_map_asset(path: str) -> MapAsset:
    """Check a local image path: extension, size cap and magic-byte signature.

    This is a header check only; a full decode is the renderer's job and may
    still fail. Nothing here opens a socket or fetches a remote resource.
    """
    raw = "" if path is None else str(path).strip()
    asset = MapAsset(
        path=raw,
        name=Path(raw).name if raw else "",
        extension=Path(raw).suffix.lower() if raw else "",
    )
    if not raw or _has_uri_scheme(raw):
        return replace(asset, reason="a local file path is required; URI/network paths are not used")
    try:
        local = Path(os.path.expanduser(raw))
        if not local.is_file():
            return replace(asset, reason="not a local regular file")
        size = local.stat().st_size
        if size <= 0:
            return replace(asset, reason="empty file")
        if size > MAX_MAP_ASSET_BYTES:
            return replace(asset, size_bytes=size, reason=f"file exceeds the {MAX_MAP_ASSET_BYTES}-byte safety cap")
        if asset.extension not in MAP_ASSET_EXTENSIONS:
            return replace(asset, size_bytes=size, reason="unsupported image extension")
        with local.open("rb") as handle:
            header = handle.read(16)
    except OSError as exc:
        return replace(asset, reason=f"local asset could not be read ({type(exc).__name__})")
    if asset.extension == ".webp":
        signature_ok = header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    else:
        signature_ok = header.startswith(_IMAGE_SIGNATURES.get(asset.extension, ()))
    reason = (
        "local image header verified; full decode depends on the renderer"
        if signature_ok
        else "image header does not match the file extension"
    )
    return replace(asset, size_bytes=size, signature_ok=signature_ok, reason=reason)


def discover_map_assets(directory: str | None, limit: int = DEFAULT_ASSET_LIMIT) -> MapAssetStatus:
    """Enumerate and validate local offline map images, deterministically.

    Enumeration is capped at ``MAX_MAP_ASSETS_SCANNED`` entries and the result
    at ``min(limit, MAX_ASSET_LIMIT)`` assets. ``state`` reports why no asset
    is available instead of silently falling back to a graticule.
    """
    limit = min(_clamp_limit(limit, DEFAULT_ASSET_LIMIT), MAX_ASSET_LIMIT)
    raw = "" if directory is None else str(directory).strip()
    if not raw:
        return MapAssetStatus(
            raw, "not_configured",
            "No offline map directory is configured (analysis.offline_map_dir).",
        )
    if _has_uri_scheme(raw):
        return MapAssetStatus(
            raw, "unsupported_path",
            "The offline map directory is a URI, not a local path; no network asset is used.",
        )
    root = Path(os.path.expanduser(raw))
    if not root.is_dir():
        return MapAssetStatus(raw, "directory_missing", f"Offline map directory does not exist: {raw}")
    scanned = 0
    truncated = False
    candidates: list[MapAsset] = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if scanned >= MAX_MAP_ASSETS_SCANNED:
                    truncated = True
                    break
                scanned += 1
                try:
                    if not entry.is_file():
                        continue
                except OSError:
                    continue
                if Path(entry.name).suffix.lower() not in MAP_ASSET_EXTENSIONS:
                    continue
                candidates.append(inspect_map_asset(entry.path))
    except OSError as exc:
        return MapAssetStatus(
            str(root), "scan_error",
            f"Offline map directory could not be scanned ({type(exc).__name__}).",
            scanned=scanned, truncated=truncated,
        )
    candidates.sort(key=lambda asset: asset.name.lower())
    valid = [asset for asset in candidates if asset.signature_ok]
    suffix = "; directory scan was truncated" if truncated else ""
    if not candidates:
        state = "empty"
        reason = "No image files were found in the offline map directory."
    elif not valid:
        state = "invalid_assets"
        reason = (
            f"{len(candidates)} candidate image(s) failed validation; "
            f"first reason: {candidates[0].reason}"
        )
    else:
        state = "available"
        reason = (
            f"{len(valid)} local map image(s) passed header validation; "
            "assets are rendered only by the local canvas"
        )
    selected = valid[0] if valid and limit > 0 else None
    return MapAssetStatus(
        str(root), state, reason + suffix,
        assets=tuple(valid[:limit]), selected=selected,
        scanned=scanned, truncated=truncated or len(valid) > limit,
    )


def describe_map_status(status: MapAssetStatus, loaded: bool | None = None) -> str:
    """Expose asset/load status honestly, including the graticule limitation."""
    base = f"Offline map assets ({status.directory or 'not configured'}): {status.reason}"
    if status.selected is None:
        if status.state == "available":
            return base + ". Assets were found but none was selected; no basemap is displayed."
        return (
            base
            + ". No local basemap image is available; the drawn graticule is a grid, "
            "not a basemap."
        )
    if loaded is None:
        return base + f". Candidate {status.selected.name} was found; the renderer has not reported a load result."
    if loaded:
        return base + f". Basemap loaded from {status.selected.name}; no network map service was used."
    return (
        base
        + f". Candidate {status.selected.name} failed to load in the renderer; "
        "showing the graticule, which is not a basemap."
    )
