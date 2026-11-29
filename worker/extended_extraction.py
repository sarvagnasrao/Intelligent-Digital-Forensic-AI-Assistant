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


def parse_registry_hive(file_content: bytes, max_records: int = 1000) -> dict[str, Any]:
    """Parse a Windows Registry hive read-only via python-registry when available."""
    import tempfile
    from pathlib import Path
    try:
        import Registry  # type: ignore
    except Exception:
        return {"available": False, "reason": "python-registry is not installed"}
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "hive"
            path.write_bytes(file_content)
            registry = Registry.Registry(str(path))
            lines = []
            count = 0
            for key in registry.walk():
                if count >= max_records:
                    lines.append(f"[truncated at {max_records} keys]")
                    break
                values = []
                for value in key.values():
                    values.append(f"{value.name()}={value.value()}")
                lines.append(f"[{key.path()}] " + " | ".join(values))
                count += 1
            return {"available": True, "text": "\n".join(lines), "records": count, "parser": "python-registry"}
    except Exception as exc:
        return {"available": False, "reason": f"Registry hive parse failed: {exc}"}


def parse_evtx(file_content: bytes, max_events: int = 1000) -> dict[str, Any]:
    """Parse a Windows EVTX log read-only via python-evtx when available."""
    import tempfile
    from pathlib import Path
    try:
        import Evtx.Evtx  # type: ignore
    except Exception:
        return {"available": False, "reason": "python-evtx is not installed"}
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "events.evtx"
            path.write_bytes(file_content)
            lines = []
            count = 0
            with Evtx.Evtx.Evtx(str(path)) as log:
                for record in log.records():
                    if count >= max_events:
                        lines.append(f"[truncated at {max_events} events]")
                        break
                    try:
                        xml = record.xml()
                    except Exception:
                        continue
                    lines.append(xml)
                    count += 1
            return {"available": True, "text": "\n".join(lines), "records": count, "parser": "python-evtx"}
    except Exception as exc:
        return {"available": False, "reason": f"EVTX parse failed: {exc}"}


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
    """Extract real audio/video metadata via mutagen using a temporary file path."""
    import tempfile
    from pathlib import Path
    try:
        from mutagen import File as MutagenFile  # type: ignore
    except Exception:
        return {"available": False, "reason": "mutagen is not installed"}
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / f"media{ext}"
            path.write_bytes(file_content)
            media = MutagenFile(str(path))
            if media is None:
                return {"available": True, "tags": {}, "info": {}, "parser": "mutagen"}
            tags = {}
            for key, value in (media.tags or {}).items():
                tags[key] = str(value)[:500]
            info = {}
            for key in ("length", "bitrate", "samplerate", "channels", "bits_per_sample"):
                value = getattr(media.info, key, None)
                if value is not None:
                    info[key] = str(value)
            return {"available": True, "tags": tags, "info": info, "parser": "mutagen"}
    except Exception as exc:
        return {"available": False, "reason": f"Media metadata parse failed: {exc}"}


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