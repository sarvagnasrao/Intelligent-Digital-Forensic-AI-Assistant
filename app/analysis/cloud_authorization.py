"""Bind automatic evidence disclosure to its exact configured destination."""
from __future__ import annotations

import hashlib
import json


def cloud_evidence_scope(selection: dict) -> str:
    identity = [
        selection["connection_id"],
        selection["endpoint"].strip().rstrip("/"),
        selection["model"],
    ]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
