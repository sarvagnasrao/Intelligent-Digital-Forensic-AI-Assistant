"""Extended forensic extraction helpers with optional-dependency handling."""
from __future__ import annotations

import json
import re
import sqlite3
from io import BytesIO
from typing import Any


def extract_exif_metadata(file_content: bytes) -> dict[str, Any] | None:
    """Return EXIF/GPS metadata when Pillow is available."""
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS, GPSTAGS
    except Exception:
        return {"available": False, "reason": "Pillow is not installed"}
    try:
        image = Image.open(BytesIO(file_content))
        raw = image._getexif() if hasattr(image, "_getexif") else None
    except Exception:
        return {"available": False, "reason": "Image could not be opened"}
    if not raw:
        return {"available": True, "tags": {}, "gps": None}
    tags = {}
    gps = {}
    for key, value in raw.items():
        name = TAGS.get(key, str(key))
        if name == "GPSInfo":
            for gk, gv in (value or {}).items():
                gps[GPSTAGS.get(gk, str(gk))] = str(gv)
        else:
            try:
                tags[name] = str(value)
            except Exception:
                tags[name] = repr(value)
    return {"available": True, "tags": tags, "gps": gps or None}


def extract_browser_history_sqlite(file_content: bytes) -> str | None:
    """Parse Chromium/Firefox history SQLite databases read-only."""
    import tempfile
    from pathlib import Path
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "history.sqlite"
            path.write_bytes(file_content)
            uri = path.as_uri() + "?mode=ro"
            connection = sqlite3.connect(uri, uri=True)
            try:
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                lines = []
                if "urls" in tables:
                    lines.append("[Chromium URLs]")
                    for url, title, visit_count in connection.execute(
                        "SELECT url, title, visit_count FROM urls ORDER BY last_visit_time DESC LIMIT 1000"
                    ).fetchall():
                        lines.append(f"{url} | {title} | visits={visit_count}")
                if "downloads" in tables:
                    lines.append("[Chromium Downloads]")
                    for target, source in connection.execute(
                        "SELECT target_path, tab_url FROM downloads LIMIT 1000"
                    ).fetchall():
                        lines.append(f"{target} <- {source}")
                if "moz_places" in tables:
                    lines.append("[Firefox Places]")
                    for url, title, visit_count in connection.execute(
                        "SELECT url, title, visit_count FROM moz_places ORDER BY last_visit_date DESC LIMIT 1000"
                    ).fetchall():
                        lines.append(f"{url} | {title} | visits={visit_count}")
                if "moz_historyvisits" in tables:
                    lines.append("[Firefox Visits]")
                    for place_id, visit_date in connection.execute(
                        "SELECT place_id, visit_date FROM moz_historyvisits ORDER BY visit_date DESC LIMIT 1000"
                    ).fetchall():
                        lines.append(f"place={place_id} date={visit_date}")
                return "\n".join(lines) if lines else None
            finally:
                connection.close()
    except Exception:
        return None


def parse_registry_hive_unavailable() -> dict[str, Any]:
    """Truthful unavailable state for native hive parsing."""
    try:
        import Registry  # type: ignore
        return {"available": True}
    except Exception:
        return {"available": False, "reason": "python-registry is not installed"}


def parse_evtx_unavailable() -> dict[str, Any]:
    try:
        import Evtx  # type: ignore
        return {"available": True}
    except Exception:
        return {"available": False, "reason": "python-evtx is not installed"}


def parse_registry_text(text: str) -> list[dict[str, str]]:
    records = []
    current_key = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            current_key = line[1:-1]
            continue
        if "=" in line and current_key:
            name, _, value = line.partition("=")
            records.append({"key": current_key, "name": name.strip('"'), "value": value.strip()})
    return records


def parse_event_log_xml(text: str) -> list[dict[str, str]]:
    import re
    events = []
    for match in re.finditer(r"<Event[^>]*>(.*?)</Event>", text, re.DOTALL):
        body = match.group(1)
        system = re.search(r"<System>(.*?)</System>", body, re.DOTALL)
        data = re.search(r"<EventData>(.*?)</EventData>", body, re.DOTALL)
        events.append({
            "system": system.group(1).strip() if system else "",
            "data": data.group(1).strip() if data else "",
        })
    return events


def extract_audio_video_metadata(file_content: bytes, ext: str) -> dict[str, Any] | None:
    try:
        import mutagen
    except Exception:
        return {"available": False, "reason": "mutagen is not installed"}
    return {"available": True, "note": "mutagen requires a file path; memory-only extraction unavailable"}


def extract_ocr_text(file_content: bytes) -> dict[str, Any] | None:
    try:
        import pytesseract
        from PIL import Image
        from io import BytesIO
        image = Image.open(BytesIO(file_content))
        text = pytesseract.image_to_string(image)
        return {"available": True, "text": text}
    except Exception as exc:
        return {"available": False, "reason": f"OCR unavailable: {exc}"}