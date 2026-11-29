"""Explicit local case-memory instructions; never evidence or cloud prompts."""
from __future__ import annotations

import re

CASE_NOTE_MODE = "case_note"
MAX_CASE_NOTE_CHARS = 1500

_REMEMBER = re.compile(
    r"^(?:(?:just|please)[,\s]+)*remember\b\s*:?\s*(?:that\s+|this:\s*)?(.*)$",
    re.IGNORECASE,
)
_RECALL = re.compile(
    r"(?:what (?:do you remember|did I (?:ask you to remember|tell you(?: to remember)?|say))"
    r"(?: about (?:this case|the case|the suspect))?"
    r"|(?:who|what) did I (?:say|tell you) (?:(?:was|is) (?:the|a) suspect|the suspect (?:was|is))"
    r"|show (?:me )?(?:the |my |this case's )?(?:case notes|remembered notes|notes)"
    r"|recall (?:my |the )?(?:case notes|notes))[\s?.!]*",
    re.IGNORECASE,
)


def case_memory_request(message: str) -> tuple[str, str] | None:
    """Recognize a deliberate note or recall without guessing investigative facts."""
    message = message.strip()
    if _RECALL.fullmatch(message):
        return "recall", ""
    if match := _REMEMBER.fullmatch(message):
        note = match[1].strip()
        if not note.endswith("?") and not re.match(r"^(?:when|where|why|how|who|what)\b", note, re.IGNORECASE):
            return "save", note
    return None
