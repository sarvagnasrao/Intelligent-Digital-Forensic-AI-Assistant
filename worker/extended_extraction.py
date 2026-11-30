"""Extended forensic extraction helpers with optional-dependency handling.

Every parser here operates on in-memory evidence bytes only.  Extracted content
is never executed and external entities are never resolved.  Structured
results carry parser identity/version, source offsets where the format exposes
them, extraction errors and an explicit metadata-versus-content distinction,
so a caller cannot mistake a parser interpretation for the original bytes.

Optional integrations (Pillow, python-registry, python-evtx, mutagen,
pytesseract) are guarded.  When one is absent the result says so and a stdlib
fallback is used where a real one is feasible; dependency detection is never
reported as parsing.
"""
from __future__ import annotations

import re
import sqlite3
import struct
import tempfile
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

PARSER_VERSION = "1.0.0"
"""Version shared by the provenance stamps emitted by this module."""


# ---------------------------------------------------------------------------
# EXIF / TIFF (stdlib byte parser, used when Pillow is absent or insufficient)
# ---------------------------------------------------------------------------

_TIFF_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
_TIFF_TYPE_FMT = {1: "B", 6: "B", 7: "B", 3: "H", 4: "I", 13: "I", 8: "h", 9: "i", 11: "f", 12: "d"}

_EXIF_TAGS = {
    0x010F: "Make", 0x0110: "Model", 0x0112: "Orientation", 0x011A: "XResolution",
    0x011B: "YResolution", 0x0128: "ResolutionUnit", 0x0131: "Software",
    0x0132: "DateTime", 0x013B: "Artist", 0x014F: "HostComputer",
    0x8298: "Copyright", 0x829A: "ExposureTime", 0x829D: "FNumber",
    0x8822: "ExposureProgram", 0x8827: "ISOSpeedRatings",
    0x9003: "DateTimeOriginal", 0x9004: "DateTimeDigitized",
    0x9201: "ShutterSpeedValue", 0x9202: "ApertureValue",
    0x9204: "ExposureBiasValue", 0x9205: "MaxApertureValue",
    0x9206: "SubjectDistance", 0x9207: "MeteringMode", 0x9208: "LightSource",
    0x9209: "Flash", 0x920A: "FocalLength", 0x927C: "MakerNote",
    0x9286: "UserComment", 0xA000: "FlashpixVersion", 0xA001: "ColorSpace",
    0xA002: "PixelXDimension", 0xA003: "PixelYDimension",
    0xA004: "RelatedSoundFile", 0xA20B: "FlashEnergy",
    0xA20E: "FocalPlaneXResolution", 0xA20F: "FocalPlaneYResolution",
    0xA210: "FocalPlaneResolutionUnit", 0xA217: "SensingMethod",
    0xA300: "FileSource", 0xA301: "SceneType", 0xA302: "CFAPattern",
    0xA401: "CustomRendered", 0xA402: "ExposureMode", 0xA403: "WhiteBalance",
    0xA404: "DigitalZoomRatio", 0xA405: "FocalLengthIn35mmFilm",
    0xA406: "SceneCaptureType", 0xA407: "GainControl", 0xA408: "Contrast",
    0xA409: "Saturation", 0xA40A: "Sharpness",
    0xA40B: "DeviceSettingDescription", 0xA40C: "SubjectDistanceRange",
    0xA420: "ImageUniqueID", 0x8769: "ExifIFD", 0x8825: "GPSIFD",
}

_GPS_TAGS = {
    1: "GPSLatitudeRef", 2: "GPSLatitude", 3: "GPSLongitudeRef",
    4: "GPSLongitude", 5: "GPSAltitudeRef", 6: "GPSAltitude",
    7: "GPSTimeStamp", 8: "GPSSatellites", 9: "GPSStatus",
    10: "GPSMeasureMode", 11: "GPSDOP", 12: "GPSSpeedRef",
    13: "GPSSpeed", 14: "GPSTrackRef", 15: "GPSTrack",
    16: "GPSImgDirectionRef", 17: "GPSImgDirection", 18: "GPSMapDatum",
    19: "GPSDestLatitudeRef", 20: "GPSDestLatitude",
    21: "GPSDestLongitudeRef", 22: "GPSDestLongitude",
    23: "GPSDestBearingRef", 24: "GPSDestBearing",
    25: "GPSDestDistanceRef", 26: "GPSDestDistance",
    27: "GPSProcessingMethod", 28: "GPSAreaInformation",
    29: "GPSDateStamp", 30: "GPSDifferential",
}


class _TiffReader:
    """Bounds-checked TIFF IFD reader; offsets are absolute in the evidence."""

    def __init__(self, data: bytes, start: int):
        self.data = data
        self.start = start
        self.errors: list[str] = []
        if start + 8 > len(data):
            raise ValueError("truncated TIFF header")
        order = data[start:start + 2]
        if order == b"II":
            self.endian = "<"
        elif order == b"MM":
            self.endian = ">"
        else:
            raise ValueError("unknown TIFF byte order")
        if self.u16(start + 2) != 42:
            raise ValueError("unsupported TIFF magic")
        self.ifd0 = self.u32(start + 4)

    def u16(self, off: int) -> int:
        if off + 2 > len(self.data):
            self.errors.append(f"u16 read beyond EOF at byte {off}")
            return 0
        return struct.unpack_from(self.endian + "H", self.data, off)[0]

    def u32(self, off: int) -> int:
        if off + 4 > len(self.data):
            self.errors.append(f"u32 read beyond EOF at byte {off}")
            return 0
        return struct.unpack_from(self.endian + "I", self.data, off)[0]

    def value(self, field: int, typ: int, count: int, raw: int, tag: int):
        size = _TIFF_TYPE_SIZES.get(typ, 1)
        total = size * count
        if total <= 4:
            loc = field + 8
            data = self.data[loc:loc + total]
        else:
            loc = self.start + raw
            data = self.data[loc:loc + total]
            if len(data) < total:
                self.errors.append(f"value of tag 0x{tag:04X} truncated (expected {total}, got {len(data)})")
        if typ == 2:  # ASCII
            return data.split(b"\x00", 1)[0].decode("latin-1", errors="replace"), loc
        if typ in (5, 10):  # RATIONAL / SRATIONAL
            fmt = "I" if typ == 5 else "i"
            vals = []
            for idx in range(count):
                pos = loc + idx * 8
                if pos + 8 > len(self.data):
                    break
                num = struct.unpack_from(self.endian + fmt, self.data, pos)[0]
                den = struct.unpack_from(self.endian + fmt, self.data, pos + 4)[0]
                vals.append(num / den if den else 0.0)
            return vals, loc
        fmt = _TIFF_TYPE_FMT.get(typ, "B")
        if fmt == "B" and typ in (6, 7):  # undefined / byte
            return data[:200].hex(), loc
        usable = min(count, len(data) // size) if size else 0
        if usable <= 0:
            return [], loc
        try:
            vals = list(struct.unpack_from(self.endian + fmt * usable, data, 0))
        except struct.error:
            self.errors.append(f"malformed value for tag 0x{tag:04X}")
            return [], loc
        return vals, loc

    def ifd(self, offset: int):
        entries: dict[int, dict[str, Any]] = {}
        off = self.start + offset
        if off + 2 > len(self.data):
            self.errors.append(f"IFD offset {offset} beyond EOF")
            return entries, 0, off
        count = self.u16(off)
        if count > 512:
            self.errors.append(f"IFD entry count {count} is implausible; capped at 512")
            count = 512
        for idx in range(count):
            field = off + 2 + idx * 12
            if field + 12 > len(self.data):
                self.errors.append(f"IFD entry {idx + 1} truncated")
                break
            tag = self.u16(field)
            typ = self.u16(field + 2)
            cnt = self.u32(field + 4)
            raw = self.u32(field + 8)
            val, loc = self.value(field, typ, cnt, raw, tag)
            entries[tag] = {"value": val, "offset": loc, "type": typ, "count": cnt}
        next_field = off + 2 + count * 12
        nxt = self.u32(next_field) if next_field + 4 <= len(self.data) else 0
        return entries, nxt, off


def _find_tiff_start(content: bytes):
    """Return (byte offset of TIFF header, container label) or (None, None)."""
    if len(content) >= 4 and content[:2] in (b"II", b"MM") and content[2:4] in (b"*\x00", b"\x00*"):
        return 0, "TIFF"
    if len(content) >= 2 and content[:2] == b"\xff\xd8":  # JPEG
        pos = 2
        while pos + 4 <= len(content):
            if content[pos] != 0xFF:
                pos += 1
                continue
            marker = content[pos + 1]
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                pos += 2
                continue
            if pos + 4 > len(content):
                break
            length = struct.unpack_from(">H", content, pos + 2)[0]
            if length < 2:
                break
            segment = content[pos + 4:pos + 2 + length]
            if marker == 0xE1 and segment.startswith(b"Exif\x00\x00"):
                return pos + 10, "JPEG APP1"
            if marker == 0xDA:  # start of scan; no APP1 EXIF before it
                break
            pos += 2 + length
    return None, None


def _as_int(value: Any):
    if isinstance(value, list):
        return int(value[0]) if value else None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _display_value(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(f"{item:.6g}" if isinstance(item, float) else str(item) for item in value)
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _exif_stdlib(file_content: bytes) -> dict[str, Any] | None:
    start, source = _find_tiff_start(file_content)
    if start is None:
        return None
    try:
        reader = _TiffReader(file_content, start)
    except Exception as exc:
        return {
            "available": True, "tags": {}, "gps": None,
            "parser": "stdlib-tiff-exif", "parser_version": PARSER_VERSION,
            "source": source, "source_offset": start, "errors": [str(exc)],
        }

    tags: dict[str, str] = {}
    offsets: dict[str, int] = {}
    gps_raw: dict[str, Any] = {}
    gps_offsets: dict[str, int] = {}

    def add_entries(entries: dict[int, dict[str, Any]], dest: dict[str, str], offmap: dict[str, int]):
        for tag, info in entries.items():
            name = _EXIF_TAGS.get(tag, f"Tag0x{tag:04X}")
            dest[name] = _display_value(info["value"])
            offmap[name] = info["offset"]

    ifd0, _, _ = reader.ifd(reader.ifd0)
    add_entries(ifd0, tags, offsets)

    exif_offset = _as_int(ifd0.get(0x8769, {}).get("value"))
    if exif_offset:
        add_entries(reader.ifd(exif_offset)[0], tags, offsets)

    gps_offset = _as_int(ifd0.get(0x8825, {}).get("value"))
    if gps_offset:
        for tag, info in reader.ifd(gps_offset)[0].items():
            name = _GPS_TAGS.get(tag, f"GPS0x{tag:04X}")
            gps_raw[name] = info["value"]
            gps_offsets[name] = info["offset"]

    gps: dict[str, str] = {}
    for name, value in gps_raw.items():
        if name in ("GPSLatitude", "GPSLongitude"):
            continue
        gps[name] = _display_value(value)

    def coordinate(name: str) -> tuple[str | None, float | None]:
        value = gps_raw.get(name)
        if not isinstance(value, list) or len(value) < 3:
            return None, None
        deg, minutes, seconds = float(value[0]), float(value[1]), float(value[2])
        return f"{deg:g} deg {minutes:g}' {seconds:g}\"", deg + minutes / 60 + seconds / 3600

    lat_dms, lat_dec = coordinate("GPSLatitude")
    lon_dms, lon_dec = coordinate("GPSLongitude")
    lat_ref = str(gps_raw.get("GPSLatitudeRef", "")).strip().upper()
    lon_ref = str(gps_raw.get("GPSLongitudeRef", "")).strip().upper()
    if lat_dms is not None:
        gps["GPSLatitude"] = f"{lat_dms} {lat_ref}".strip()
        gps["GPSLatitudeDecimal"] = f"{-lat_dec if lat_ref == 'S' else lat_dec:.6f}"
    if lon_dms is not None:
        gps["GPSLongitude"] = f"{lon_dms} {lon_ref}".strip()
        gps["GPSLongitudeDecimal"] = f"{-lon_dec if lon_ref == 'W' else lon_dec:.6f}"

    return {
        "available": True,
        "tags": tags,
        "gps": gps or None,
        "parser": "stdlib-tiff-exif",
        "parser_version": PARSER_VERSION,
        "source": source,
        "source_offset": start,
        "source_offsets": {**offsets, **{f"GPS:{k}": v for k, v in gps_offsets.items()}},
        "content_kind": "metadata-only",
        "errors": reader.errors,
    }


def extract_exif_metadata(file_content: bytes, warnings: list[str] | None = None) -> dict[str, Any] | None:
    """Return EXIF/GPS metadata with provenance.

    A real stdlib JPEG/TIFF byte parser is tried first (no dependency needed).
    Pillow, when present, is a fallback for other image containers.  GPS
    rational values are converted to decimal degrees while the raw DMS and
    hemisphere references are retained.
    """
    result = _exif_stdlib(file_content)
    if result is not None:
        if warnings is not None:
            for error in result.get("errors", []):
                warnings.append(f"EXIF: {error}")
        return result
    try:
        import PIL
        from PIL import Image
        from PIL.ExifTags import TAGS, GPSTAGS
    except Exception:
        return {
            "available": False,
            "reason": "no stdlib JPEG/TIFF EXIF found and Pillow is not installed",
            "parser": None, "parser_version": PARSER_VERSION, "errors": [],
        }
    try:
        image = Image.open(BytesIO(file_content))
        raw = image._getexif() if hasattr(image, "_getexif") else None
    except Exception as exc:
        return {
            "available": False, "reason": f"Image could not be opened: {exc}",
            "parser": "Pillow", "errors": [str(exc)],
        }
    tags: dict[str, str] = {}
    gps: dict[str, str] = {}
    for key, value in (raw or {}).items():
        name = TAGS.get(key, str(key))
        if name == "GPSInfo":
            for gk, gv in (value or {}).items():
                gps[GPSTAGS.get(gk, str(gk))] = str(gv)
        else:
            tags[name] = str(value)
    return {
        "available": True, "tags": tags, "gps": gps or None,
        "parser": "Pillow", "parser_version": getattr(PIL, "__version__", "unknown"),
        "source_offsets": {}, "content_kind": "metadata-only", "errors": [],
    }


# ---------------------------------------------------------------------------
# Browser history / structured SQLite
# ---------------------------------------------------------------------------

_CHROME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


def _browser_time(kind: str, raw: Any) -> str:
    if raw is None:
        return ""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return str(raw)
    try:
        if kind == "chrome":
            iso = (_CHROME_EPOCH + timedelta(microseconds=value)).isoformat()
        else:  # firefox/moz: microseconds since Unix epoch
            iso = datetime.fromtimestamp(value / 1_000_000, timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        iso = "out-of-range"
    return f"{value} -> {iso}"


def extract_browser_history_sqlite(
    file_content: bytes,
    warnings: list[str] | None = None,
    max_rows: int = 1000,
) -> str | None:
    """Parse Chromium/Firefox history SQLite read-only, with provenance.

    The evidence is copied to a temporary file and opened with a ``mode=ro``
    URI; the original bytes are never modified.  WAL/SHM sidecars are not
    supplied by a byte-only caller, so a note records that recent visits may be
    missing.  Original timestamp integers and normalised UTC values are both
    emitted, and truncation is explicit rather than silent.
    """
    sections: list[str] = [
        f"[browser-history parser: stdlib-sqlite v{PARSER_VERSION}]",
        "[source: read-only SQLite URI; WAL/SHM sidecars unavailable from byte input; recent visits may be missing]",
    ]
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "history.sqlite"
            path.write_bytes(file_content)
            connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            try:
                tables = {row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
                schema = "chromium" if "urls" in tables else ("firefox" if "moz_places" in tables else "unknown")
                sections.append(f"[schema: {schema}; tables: {', '.join(sorted(tables))}]")

                plans = [
                    ("Chromium URLs", "urls",
                     "SELECT url, title, visit_count, last_visit_time FROM urls ORDER BY last_visit_time DESC",
                     ("url", "title", "visits", "last_visit_time"), 3, "chrome"),
                    ("Chromium Visits", "visits",
                     "SELECT id, url, visit_time, from_visit, transition FROM visits ORDER BY visit_time DESC",
                     ("visit_id", "url_id", "visit_time", "from_visit", "transition"), 2, "chrome"),
                    ("Chromium Downloads", "downloads",
                     "SELECT target_path, tab_url, start_time, received_bytes FROM downloads ORDER BY start_time DESC",
                     ("target_path", "tab_url", "start_time", "received_bytes"), 2, "chrome"),
                    ("Firefox Places", "moz_places",
                     "SELECT url, title, visit_count, last_visit_date FROM moz_places ORDER BY last_visit_date DESC",
                     ("url", "title", "visits", "last_visit_date"), 3, "firefox"),
                    ("Firefox Visits", "moz_historyvisits",
                     "SELECT id, place_id, visit_date, visit_type FROM moz_historyvisits ORDER BY visit_date DESC",
                     ("visit_id", "place_id", "visit_date", "visit_type"), 2, "firefox"),
                ]
                found = False
                for title, table, select, labels, time_index, kind in plans:
                    if table not in tables:
                        continue
                    try:
                        total = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                        rows = connection.execute(f"{select} LIMIT {max_rows}").fetchall()
                    except sqlite3.Error as exc:
                        message = f"browser table {table} could not be read: {exc}"
                        if warnings is not None:
                            warnings.append(message)
                        sections.append(f"[{title}: unavailable - {exc}]")
                        continue
                    found = True
                    sections.append(f"[{title}]")
                    for row in rows:
                        cells = []
                        for index, (label, value) in enumerate(zip(labels, row)):
                            shown = _browser_time(kind, value) if index == time_index else str(value)
                            cells.append(f"{label}={shown}")
                        sections.append(" | ".join(cells))
                    if total > len(rows):
                        sections.append(f"[truncated: showed {len(rows)} of {total} rows]")
                return "\n".join(sections) if found else None
            finally:
                connection.close()
    except Exception as exc:
        message = f"browser history parse failed: {exc}"
        if warnings is not None:
            warnings.append(message)
        return None


# ---------------------------------------------------------------------------
# Native registry hive / EVTX (optional libraries, guarded and truthful)
# ---------------------------------------------------------------------------

def parse_registry_hive(file_content: bytes, max_records: int = 1000, warnings: list[str] | None = None) -> dict[str, Any]:
    """Parse a Windows Registry hive read-only via python-registry when present."""
    try:
        import Registry  # type: ignore
    except Exception:
        reason = "python-registry is not installed; native hive bytes were not parsed"
        if warnings is not None:
            warnings.append(reason)
        return {
            "available": False, "reason": reason, "parser": None,
            "parser_version": PARSER_VERSION, "errors": [], "content_kind": "none",
        }
    try:
        version = getattr(Registry, "__version__", "unknown")
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "hive"
            path.write_bytes(file_content)
            registry = Registry.Registry(str(path))
            lines: list[str] = []
            count = 0
            errors: list[str] = []
            for key in registry.walk():
                if count >= max_records:
                    lines.append(f"[truncated at {max_records} keys]")
                    break
                values = []
                for value in key.values():
                    try:
                        values.append(f"{value.name()}={value.value()}")
                    except Exception as exc:
                        errors.append(f"{key.path()}: value read failed: {exc}")
                lines.append(f"[{key.path()}] " + " | ".join(values))
                count += 1
            return {
                "available": True, "text": "\n".join(lines), "records": count,
                "parser": "python-registry", "parser_version": version,
                "source_offsets": {}, "content_kind": "metadata-and-values",
                "errors": errors,
            }
    except Exception as exc:
        reason = f"Registry hive parse failed: {exc}"
        if warnings is not None:
            warnings.append(reason)
        return {
            "available": False, "reason": reason, "parser": "python-registry",
            "parser_version": PARSER_VERSION, "errors": [str(exc)], "content_kind": "none",
        }


def parse_evtx(file_content: bytes, max_events: int = 1000, warnings: list[str] | None = None) -> dict[str, Any]:
    """Parse a Windows EVTX log read-only via python-evtx when present."""
    try:
        import Evtx.Evtx  # type: ignore
    except Exception:
        reason = "python-evtx is not installed; EVTX records were not parsed"
        if warnings is not None:
            warnings.append(reason)
        return {
            "available": False, "reason": reason, "parser": None,
            "parser_version": PARSER_VERSION, "errors": [], "content_kind": "none",
        }
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "events.evtx"
            path.write_bytes(file_content)
            lines: list[str] = []
            errors: list[str] = []
            count = 0
            with Evtx.Evtx.Evtx(str(path)) as log:
                for record in log.records():
                    if count >= max_events:
                        lines.append(f"[truncated at {max_events} events]")
                        break
                    try:
                        xml = record.xml()
                    except Exception as exc:
                        errors.append(f"record {count + 1}: {exc}")
                        continue
                    lines.append(xml)
                    count += 1
            return {
                "available": True, "text": "\n".join(lines), "records": count,
                "parser": "python-evtx", "parser_version": PARSER_VERSION,
                "source_offsets": {}, "content_kind": "event-records",
                "errors": errors,
            }
    except Exception as exc:
        reason = f"EVTX parse failed: {exc}"
        if warnings is not None:
            warnings.append(reason)
        return {
            "available": False, "reason": reason, "parser": "python-evtx",
            "parser_version": PARSER_VERSION, "errors": [str(exc)], "content_kind": "none",
        }


# ---------------------------------------------------------------------------
# Windows .reg text exports (real stdlib parser)
# ---------------------------------------------------------------------------

def _reg_unescape(text: str) -> str:
    return re.sub(r'\\(["\\])', r"\1", text)


def parse_registry_text(
    text: str | bytes,
    warnings: list[str] | None = None,
    max_records: int = 10000,
) -> list[dict[str, str]]:
    """Parse a REGEDIT4 / Windows Registry Editor 5.00 text export.

    Handles UTF-8/UTF-16 BOMs, comments, key deletion sections (``[-key]``),
    default values (``@=``), quoted/unquoted value names, ``dword``/``qword``,
    ``hex``/``hex(n):`` byte lists with backslash continuations, quoted strings
    and value deletions (``name=-``).

    Each record keeps backward-compatible ``key``/``name``/``value`` fields and
    adds provenance: ``type`` (registry value type), ``line`` (source line
    number), ``raw`` (original text) and ``deleted``.
    """
    if isinstance(text, bytes):
        if text.startswith(b"\xff\xfe"):
            text = text[2:].decode("utf-16-le", errors="replace")
        elif text.startswith(b"\xfe\xff"):
            text = text[2:].decode("utf-16-be", errors="replace")
        elif text.startswith(b"\xef\xbb\xbf"):
            text = text[3:].decode("utf-8", errors="replace")
        else:
            text = text.decode("utf-8", errors="replace")
    elif text.startswith("\ufeff"):
        text = text[1:]

    lines = text.splitlines()
    records: list[dict[str, str]] = []
    current_key: str | None = None
    key_deleted = False
    warned_truncation = False

    def add(name: str, value: str, kind: str, line_no: int, raw: str, deleted: bool = False):
        nonlocal warned_truncation
        if len(records) >= max_records:
            if warnings is not None and not warned_truncation:
                warnings.append(f"registry export truncated at {max_records} values")
                warned_truncation = True
            return
        records.append({
            "key": current_key or "", "name": name, "value": value,
            "type": kind, "line": str(line_no), "raw": raw,
            "deleted": "1" if deleted else "0",
        })

    index = 0
    while index < len(lines):
        line_no = index + 1
        line = lines[index]
        index += 1
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#")):
            continue
        lowered = stripped.lower()
        if lowered.startswith("windows registry editor") or stripped.upper() == "REGEDIT4":
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            key = stripped[1:-1]
            key_deleted = key.startswith("-")
            if key_deleted:
                key = key[1:]
            current_key = key
            if key_deleted:
                add("(key)", "", "key-delete", line_no, stripped, deleted=True)
            continue
        if current_key is None:
            if warnings is not None:
                warnings.append(f"line {line_no}: registry value outside any key")
            continue
        if "=" not in line:
            continue

        name_raw, _, value_raw = line.partition("=")
        name_raw = name_raw.strip()
        # REG hex values continue on following indented lines with a trailing '\'.
        if value_raw.lstrip().lower().startswith("hex") and value_raw.rstrip().endswith("\\"):
            value_raw = value_raw.rstrip()[:-1]
            while index < len(lines):
                continuation = lines[index].strip()
                index += 1
                value_raw += continuation
                if not continuation.endswith("\\"):
                    break
                value_raw = value_raw[:-1]
        value_raw = value_raw.strip()

        if name_raw == "@":
            name = "(Default)"
        elif name_raw.startswith('"') and name_raw.endswith('"'):
            name = _reg_unescape(name_raw[1:-1])
        else:
            name = name_raw

        if value_raw == "-":
            add(name, "", "value-delete", line_no, line.strip(), deleted=True)
            continue
        lowered_value = value_raw.lower()
        if lowered_value.startswith("dword:"):
            add(name, value_raw[6:].strip(), "REG_DWORD", line_no, line.strip())
        elif lowered_value.startswith("qword:"):
            add(name, value_raw[6:].strip(), "REG_QWORD", line_no, line.strip())
        elif lowered_value.startswith("hex"):
            match = re.match(r"hex(?:\([0-9a-fA-F]+\))?:\s*(.*)$", value_raw, re.IGNORECASE)
            body = match.group(1) if match else value_raw[4:]
            add(name, re.sub(r"\s*,\s*", ",", body.strip()), "REG_BINARY", line_no, line.strip())
        elif value_raw.startswith('"') and value_raw.endswith('"'):
            add(name, _reg_unescape(value_raw[1:-1]), "REG_SZ", line_no, line.strip())
        else:
            add(name, value_raw, "REG_SZ", line_no, line.strip())
    return records


# ---------------------------------------------------------------------------
# Windows Event Log XML exports (stdlib ElementTree, raw source retained)
# ---------------------------------------------------------------------------

def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_event_log_xml(text: str, warnings: list[str] | None = None) -> list[dict[str, str]]:
    """Parse exported <Event> XML into structured records with source offsets.

    ``system``/``data`` remain readable strings for existing callers; ``raw``
    and ``offset`` preserve the original source.  No external entities are
    resolved.
    """
    events: list[dict[str, str]] = []
    # Namespace prefixes may be declared on the document element rather than
    # on each <Event>.  Re-declare them on the extracted fragment so a valid
    # export does not fail solely because of the extraction boundary.
    namespace_attrs = "".join(re.findall(
        r'\s+xmlns(?::[\w.-]+)?\s*=\s*"[^"]*"', text[:4096]
    ))
    for index, match in enumerate(re.finditer(r"<Event(?:\s[^>]*)?>(.*?)</Event>", text, re.DOTALL), 1):
        raw = match.group(0)
        record: dict[str, str] = {
            "index": str(index), "offset": str(match.start()), "raw": raw,
            "system": "", "data": "",
        }
        opening_end = raw.find(">")
        fragment = raw
        if namespace_attrs and "xmlns" not in raw[:opening_end + 1]:
            fragment = raw[:opening_end] + namespace_attrs + raw[opening_end:]
        try:
            root = ET.fromstring(fragment)
        except ET.ParseError as exc:
            if warnings is not None:
                warnings.append(f"event {index}: XML parse failed: {exc}")
            system = re.search(r"<System>(.*?)</System>", raw, re.DOTALL)
            data = re.search(r"<EventData>(.*?)</EventData>", raw, re.DOTALL)
            record["system"] = system.group(1).strip() if system else ""
            record["data"] = data.group(1).strip() if data else ""
            record["error"] = str(exc)
            events.append(record)
            continue
        system_fields: list[str] = []
        data_fields: list[str] = []
        for element in root.iter():
            name = _local_name(element.tag)
            value = (element.text or "").strip()
            if name in {"Provider", "EventID", "Version", "Level", "Task", "Opcode",
                        "Keywords", "TimeCreated", "EventRecordID", "Correlation",
                        "Execution", "Channel", "Computer", "Security"}:
                if not value and element.attrib:
                    value = ", ".join(f"{k}={v}" for k, v in element.attrib.items())
                if value:
                    system_fields.append(f"{name}: {value}")
            if name == "Data":
                data_fields.append(f"{element.attrib.get('Name', 'value')}={value}")
        record["system"] = " | ".join(system_fields)
        record["data"] = " | ".join(data_fields)
        events.append(record)
    return events


# ---------------------------------------------------------------------------
# Audio/video metadata: stdlib container parsers, mutagen as optional fallback
# ---------------------------------------------------------------------------

_ID3_V2_NAMES = {
    "TIT2": "title", "TPE1": "artist", "TPE2": "album_artist", "TALB": "album",
    "TYER": "year", "TDRC": "date", "TRCK": "track", "TPOS": "disc",
    "TCON": "genre", "COMM": "comment", "TCOM": "composer", "TCOP": "copyright",
    "TENC": "encoder", "TPUB": "publisher", "TSSE": "encoding_settings",
    "TXXX": "user_text", "WOAR": "artist_url", "WXXX": "user_url",
}

_ID3_V1_GENRES = {
    0: "Blues", 1: "Classic Rock", 2: "Country", 3: "Dance", 4: "Disco",
    5: "Funk", 6: "Grunge", 7: "Hip-Hop", 8: "Jazz", 9: "Metal",
    10: "New Age", 11: "Oldies", 12: "Other", 13: "Pop", 14: "R&B",
    15: "Rap", 16: "Reggae", 17: "Rock", 18: "Techno", 19: "Industrial",
    20: "Alternative", 21: "Ska", 22: "Death Metal", 23: "Pranks",
    24: "Soundtrack", 25: "Euro-Techno", 26: "Ambient", 27: "Trip-Hop",
    28: "Vocal", 29: "Jazz+Funk", 32: "Classical", 33: "Instrumental",
    34: "Acid", 35: "House", 36: "Game", 37: "Sound Clip", 38: "Gospel",
    39: "Noise", 40: "AlternRock", 41: "Bass", 42: "Soul", 43: "Punk",
    44: "Space", 45: "Meditative", 46: "Instrumental Pop", 49: "Polka",
    50: "Rock'n'Roll", 51: "Latin", 52: "Showtunes", 53: "Trailer",
    54: "Progressive Rock", 55: "Psychedelic Rock", 61: "Speech",
    62: "Chant", 63: "Prehistoric", 64: "Club", 65: "Tango", 66: "Samba",
    67: "Folk", 68: "Gothic Rock", 74: "Acid Punk", 75: "Acid Jazz",
    79: "Dance Hall", 80: "Goa", 101: "Indie", 102: "Speedcore",
    125: "Instrumental", 126: "Dance", 127: "Hardcore",
}

_MP4_ATOMS = {
    "\u00a9nam": "title", "\u00a9ART": "artist", "aART": "album_artist",
    "\u00a9alb": "album", "\u00a9day": "date", "\u00a9gen": "genre",
    "\u00a9too": "encoder", "\u00a9cmt": "comment", "\u00a9cpy": "copyright",
    "trkn": "track", "disk": "disc", "covr": "cover_art",
}

_VORBIS_NAMES = {
    "TITLE": "title", "ARTIST": "artist", "ALBUM": "album", "ALBUMARTIST": "album_artist",
    "DATE": "date", "GENRE": "genre", "COMMENT": "comment", "ENCODER": "encoder",
    "TRACKNUMBER": "track", "COPYRIGHT": "copyright",
}


def _syncsafe(raw: bytes) -> int:
    return ((raw[0] & 0x7F) << 21) | ((raw[1] & 0x7F) << 14) | ((raw[2] & 0x7F) << 7) | (raw[3] & 0x7F)


def _decode_id3_text(encoding: int, raw: bytes) -> str:
    if encoding in (0, 3):
        raw = raw.split(b"\x00", 1)[0]
    if encoding == 0:
        return raw.decode("latin-1", errors="replace")
    if encoding == 3:
        return raw.decode("utf-8", errors="replace")
    if encoding == 1:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw.decode("utf-16", errors="replace").rstrip("\x00")
        return raw.decode("utf-16-le", errors="replace").rstrip("\x00")
    if encoding == 2:
        return raw.decode("utf-16-be", errors="replace").rstrip("\x00")
    return raw.decode("latin-1", errors="replace")


def _id3_metadata(data: bytes):
    tags: dict[str, str] = {}
    offsets: dict[str, int] = {}
    errors: list[str] = []
    if len(data) >= 10 and data[:3] == b"ID3":
        major = data[3]
        flags = data[5]
        size = _syncsafe(data[6:10])
        pos = 10
        end = min(len(data), 10 + size)
        if flags & 0x40 and pos + 4 <= end:
            ext = _syncsafe(data[pos:pos + 4]) if major >= 4 else struct.unpack_from(">I", data, pos)[0]
            pos += ext
        while pos + 10 <= end:
            frame_id = data[pos:pos + 4]
            if frame_id == b"\x00\x00\x00\x00":
                break
            frame_size = _syncsafe(data[pos + 4:pos + 8]) if major >= 4 else struct.unpack_from(">I", data, pos + 4)[0]
            if frame_size <= 0 or pos + 10 + frame_size > end:
                errors.append(f"ID3 frame at byte {pos} has invalid size")
                break
            payload = data[pos + 10:pos + 10 + frame_size]
            fid = frame_id.decode("latin-1", errors="replace")
            name = _ID3_V2_NAMES.get(fid, fid)
            if name not in tags:
                if fid.startswith("T"):
                    tags[name] = _decode_id3_text(payload[0] if payload else 0, payload[1:])
                elif fid == "COMM":
                    tags[name] = _decode_id3_text(payload[0] if payload else 0, payload[4:] or payload[1:])
                else:
                    tags[name] = payload[:200].hex()
                offsets[name] = pos
            pos += 10 + frame_size
    if len(data) >= 128 and data[-128:-125] == b"TAG":
        for name, start, end in (
            ("title", 3, 33), ("artist", 33, 63), ("album", 63, 93),
            ("year", 93, 97), ("comment", 97, 127),
        ):
            value = data[-128 + start:-128 + end].decode("latin-1", errors="replace").strip("\x00 ")
            if value:
                tags.setdefault(name, value)
                offsets.setdefault(name, len(data) - 128 + start)
        genre = _ID3_V1_GENRES.get(data[-1])
        if genre:
            tags.setdefault("genre", genre)
    return {"tags": tags, "info": {}, "offsets": offsets, "errors": errors} if tags or errors else None


def _media_boxes(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8].decode("latin-1", errors="replace")
        header = 8
        if size == 1:
            if pos + 16 > end:
                break
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            break
        yield kind, pos, header, size
        pos += size


def _mp4_metadata(data: bytes):
    tags: dict[str, str] = {}
    info: dict[str, str] = {}
    offsets: dict[str, int] = {}
    errors: list[str] = []
    moov = None
    for kind, pos, header, size in _media_boxes(data, 0, len(data)):
        if kind == "moov":
            moov = (pos, header, size)
            break
    if moov is None:
        return None
    moov_pos, moov_header, moov_size = moov
    for kind, pos, header, size in _media_boxes(data, moov_pos + moov_header, moov_pos + moov_size):
        if kind == "mvhd" and pos + header < len(data):
            try:
                version = data[pos + header]
                if version == 0:
                    timescale = struct.unpack_from(">I", data, pos + header + 12)[0]
                    duration = struct.unpack_from(">I", data, pos + header + 16)[0]
                else:
                    timescale = struct.unpack_from(">I", data, pos + header + 20)[0]
                    duration = struct.unpack_from(">Q", data, pos + header + 24)[0]
                if timescale:
                    info["duration_seconds"] = f"{duration / timescale:.3f}"
            except struct.error as exc:
                errors.append(f"mvhd malformed: {exc}")
        if kind != "udta":
            continue
        for child, cpos, cheader, csize in _media_boxes(data, pos + header, pos + size):
            if child != "meta":
                continue
            meta_children_start = cpos + cheader + 4  # version/flags
            for grandchild, gpos, gheader, gsize in _media_boxes(data, meta_children_start, cpos + csize):
                if grandchild != "ilst":
                    continue
                for atom, apos, aheader, asize in _media_boxes(data, gpos + gheader, gpos + gsize):
                    name = _MP4_ATOMS.get(atom, atom)
                    for data_box, dpos, dheader, dsize in _media_boxes(data, apos + aheader, apos + asize):
                        if data_box != "data":
                            continue
                        # The 'data' box starts with a 4-byte type/locale
                        # field; some writers add a further 4 reserved bytes.
                        raw_payload = data[dpos + dheader:dpos + dsize]
                        if atom in ("trkn", "disk") and len(raw_payload) >= 10:
                            payload = raw_payload[4:]
                            value = ".".join(str(byte) for byte in payload[2:6])
                        else:
                            candidates = []
                            for skip in (4, 8):
                                text = raw_payload[skip:].decode("utf-8", errors="replace").strip("\x00 ")
                                candidates.append(text)
                            value = max(
                                candidates,
                                key=lambda text: sum(1 for char in text[:40] if char.isprintable()),
                            )
                        if value and name not in tags:
                            tags[name] = value
                            offsets[name] = apos
                        break
    return {"tags": tags, "info": info, "offsets": offsets, "errors": errors} if tags or info or errors else None


def _wav_metadata(data: bytes):
    tags: dict[str, str] = {}
    info: dict[str, str] = {}
    offsets: dict[str, int] = {}
    errors: list[str] = []
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    byte_rate = 0
    pos = 12
    while pos + 8 <= len(data):
        kind = data[pos:pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]
        body = data[pos + 8:pos + 8 + size]
        if kind == b"fmt " and len(body) >= 16:
            audio_format, channels, sample_rate, byte_rate, _, bits = struct.unpack_from("<HHIIHH", body, 0)
            info["audio_format"] = {1: "PCM", 3: "IEEE float", 0xFFFE: "extensible"}.get(audio_format, str(audio_format))
            info["channels"] = str(channels)
            info["sample_rate"] = str(sample_rate)
            info["bits_per_sample"] = str(bits)
            offsets.update({
                "channels": pos + 10, "sample_rate": pos + 12, "bits_per_sample": pos + 22,
            })
        elif kind == b"data" and byte_rate:
            info["duration_seconds"] = f"{len(body) / byte_rate:.3f}"
        elif kind == b"LIST" and body[:4] == b"INFO":
            sub = 4
            while sub + 8 <= len(body):
                tag = body[sub:sub + 4].decode("latin-1", errors="replace")
                length = struct.unpack_from("<I", body, sub + 4)[0]
                value = body[sub + 8:sub + 8 + length].decode("latin-1", errors="replace").strip("\x00 ")
                name = {"INAM": "title", "IART": "artist", "IPRD": "album", "ICMT": "comment"}.get(tag)
                if name and value:
                    tags[name] = value
                    offsets[name] = pos + 8 + sub
                sub += 8 + length + (length % 2)
        pos += 8 + size + (size % 2)
    return {"tags": tags, "info": info, "offsets": offsets, "errors": errors} if tags or info or errors else None


def _flac_metadata(data: bytes):
    tags: dict[str, str] = {}
    info: dict[str, str] = {}
    offsets: dict[str, int] = {}
    errors: list[str] = []
    if not data.startswith(b"fLaC"):
        return None
    pos = 4
    while pos + 4 <= len(data):
        header = data[pos]
        last = bool(header & 0x80)
        kind = header & 0x7F
        length = int.from_bytes(data[pos + 1:pos + 4], "big")
        body = data[pos + 4:pos + 4 + length]
        if len(body) < length:
            errors.append(f"FLAC block {kind} at byte {pos} truncated")
            break
        if kind == 0 and len(body) >= 18:  # STREAMINFO
            packed = int.from_bytes(body[10:18], "big")
            sample_rate = packed >> 44
            channels = ((packed >> 41) & 0x7) + 1
            bits = ((packed >> 36) & 0x1F) + 1
            total_samples = packed & ((1 << 36) - 1)
            info.update({
                "sample_rate": str(sample_rate), "channels": str(channels),
                "bits_per_sample": str(bits),
            })
            if sample_rate:
                info["duration_seconds"] = f"{total_samples / sample_rate:.3f}"
            offsets["sample_rate"] = pos + 14
        elif kind == 4:  # VORBIS_COMMENT
            cursor = 0
            if cursor + 4 > len(body):
                pos += 4 + length
                if last:
                    break
                continue
            vendor_len = struct.unpack_from("<I", body, cursor)[0]
            cursor += 4 + vendor_len
            if cursor + 4 <= len(body):
                count = struct.unpack_from("<I", body, cursor)[0]
                cursor += 4
                for _ in range(min(count, 500)):
                    if cursor + 4 > len(body):
                        break
                    entry_len = struct.unpack_from("<I", body, cursor)[0]
                    cursor += 4
                    entry = body[cursor:cursor + entry_len].decode("utf-8", errors="replace")
                    cursor += entry_len
                    if "=" in entry:
                        key, value = entry.split("=", 1)
                        name = _VORBIS_NAMES.get(key.upper(), key)
                        tags[name] = value
                        offsets[name] = pos + 4
        pos += 4 + length
        if last:
            break
    return {"tags": tags, "info": info, "offsets": offsets, "errors": errors} if tags or info or errors else None


def _stdlib_media_metadata(file_content: bytes, ext: str):
    if file_content[:3] == b"ID3" or file_content[-128:-125] == b"TAG" or ext == ".mp3":
        raw, parser = _id3_metadata(file_content), "stdlib-id3"
    elif file_content[4:8] == b"ftyp" or ext in (".mp4", ".m4a", ".m4v", ".mov"):
        raw, parser = _mp4_metadata(file_content), "stdlib-mp4"
    elif (file_content[:4] == b"RIFF" and file_content[8:12] == b"WAVE") or ext == ".wav":
        raw, parser = _wav_metadata(file_content), "stdlib-wav"
    elif file_content[:4] == b"fLaC" or ext == ".flac":
        raw, parser = _flac_metadata(file_content), "stdlib-flac"
    else:
        return None
    if raw is None:
        return None
    return {
        "available": True, "tags": raw["tags"], "info": raw["info"],
        "parser": parser, "parser_version": PARSER_VERSION,
        "source_offsets": raw["offsets"], "content_kind": "metadata-only",
        "errors": raw["errors"],
    }


def extract_audio_video_metadata(
    file_content: bytes,
    ext: str,
    warnings: list[str] | None = None,
) -> dict[str, Any] | None:
    """Extract real container metadata.

    A real stdlib parser handles ID3, MP4/M4A, WAV and FLAC.  mutagen remains
    an optional fallback for containers the stdlib parsers do not recognise;
    when neither can parse the bytes the result says so instead of inventing
    tags.  No audio/video content is decoded or executed.
    """
    result = _stdlib_media_metadata(file_content, (ext or "").lower())
    if result is not None:
        if warnings is not None:
            for error in result.get("errors", []):
                warnings.append(f"{result['parser']}: {error}")
        return result
    try:
        from mutagen import File as MutagenFile  # type: ignore
    except Exception:
        reason = "mutagen is not installed and no stdlib container parser matched"
        if warnings is not None:
            warnings.append(reason)
        return {
            "available": False, "reason": reason, "parser": None,
            "parser_version": PARSER_VERSION, "errors": [], "content_kind": "none",
        }
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / f"media{(ext or '').lower()}"
            path.write_bytes(file_content)
            media = MutagenFile(str(path))
            if media is None:
                return {
                    "available": True, "tags": {}, "info": {}, "parser": "mutagen",
                    "parser_version": PARSER_VERSION, "source_offsets": {},
                    "content_kind": "metadata-only", "errors": [],
                }
            tags = {key: str(value)[:500] for key, value in (media.tags or {}).items()}
            info = {}
            for key in ("length", "bitrate", "samplerate", "channels", "bits_per_sample"):
                value = getattr(media.info, key, None)
                if value is not None:
                    info[key] = str(value)
            return {
                "available": True, "tags": tags, "info": info, "parser": "mutagen",
                "parser_version": PARSER_VERSION, "source_offsets": {},
                "content_kind": "metadata-only", "errors": [],
            }
    except Exception as exc:
        reason = f"Media metadata parse failed: {exc}"
        if warnings is not None:
            warnings.append(reason)
        return {
            "available": False, "reason": reason, "parser": "mutagen",
            "parser_version": PARSER_VERSION, "errors": [str(exc)], "content_kind": "none",
        }


# ---------------------------------------------------------------------------
# OCR (optional, guarded)
# ---------------------------------------------------------------------------

def extract_ocr_text(file_content: bytes, warnings: list[str] | None = None) -> dict[str, Any] | None:
    """Run OCR only when both the engine and an image decoder are available."""
    try:
        import pytesseract  # type: ignore
        from PIL import Image
        from io import BytesIO
        image = Image.open(BytesIO(file_content))
        text = pytesseract.image_to_string(image)
        return {
            "available": True, "text": text, "parser": "pytesseract",
            "parser_version": getattr(pytesseract, "__version__", "unknown"),
            "content_kind": "derived-content", "errors": [],
        }
    except Exception as exc:
        reason = f"OCR unavailable: {exc}"
        if warnings is not None:
            warnings.append(reason)
        return {
            "available": False, "reason": reason, "parser": None,
            "parser_version": PARSER_VERSION, "errors": [str(exc)], "content_kind": "none",
        }
