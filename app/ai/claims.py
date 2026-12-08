"""Split an AI answer into sentences that can be checked against its sources.

Joining the segment texts always gives back the reply unchanged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

_LABEL = r"\[Source\s+\d+(?:\s*,\s*\d+)*\]"
_LABELS = re.compile(_LABEL, re.IGNORECASE)
# End of sentence: punctuation, any labels that trail it, space, then no lower case.
_BOUNDARY = re.compile(
    rf"[.!?][\"')\]*_]*(?:\s*(?i:{_LABEL}))*+\s+(?![a-z\s])"
)
_ABBREVIATION = re.compile(r"\b(?:e\.g|i\.e|etc|vs|Mr|Mrs|Ms|Dr|No|approx)\.\s*$")
_ITEM = re.compile(r"\s*(?:[-*+•]|\d+[.)])\s")


@dataclass(frozen=True)
class Segment:
    text: str
    kind: Literal["claim", "unsourced", "other"]
    sources: tuple[int, ...]


def _line_kind(line: str) -> str:
    stripped = line.strip()
    if not stripped:
        return "blank"
    if stripped.startswith("```"):
        return "fence"
    if stripped.startswith("|"):
        return "table"
    if stripped.startswith("Warning:"):
        return "warning"
    if stripped.startswith("#"):
        return "heading"
    return "item" if _ITEM.match(line) else "text"


def _blocks(answer: str) -> list[tuple[str, str]]:
    blocks: list[list[str]] = []  # [kind, text]
    fenced = False
    previous = "blank"
    for line in answer.splitlines(keepends=True):
        kind = _line_kind(line)
        if fenced:
            blocks[-1][1] += line
            fenced = kind != "fence"
            previous = "blank"
            continue
        continues = (
            (kind == "table" and previous == "table")
            or (kind == "text" and previous in ("text", "warning"))
            or (kind == "text" and previous == "item" and line[0] in " \t")
        )
        if blocks and (kind == "blank" or continues):
            blocks[-1][1] += line
        else:
            blocks.append(["other" if kind == "blank" else kind, line])
        fenced = kind == "fence"
        if not continues:
            previous = kind
    return [(kind, text) for kind, text in blocks]


def _sentences(text: str) -> list[str]:
    pieces, start = [], 0
    for match in _BOUNDARY.finditer(text):
        if _ABBREVIATION.search(text[start:match.end()]):
            continue
        pieces.append(text[start:match.end()])
        start = match.end()
    pieces.append(text[start:])
    return [piece for piece in pieces if piece]


def split_claims(answer: str, source_numbers: set[int]) -> list[Segment]:
    """Segments of the answer; an empty list means show the whole answer."""
    segments = []
    for kind, block in _blocks(answer):
        if kind not in ("text", "item"):
            segments.append(Segment(block, "other", ()))
            continue
        for piece in _sentences(block) if kind == "text" else [block]:
            sources = tuple(dict.fromkeys(
                number
                for label in _LABELS.findall(piece)
                for number in map(int, re.findall(r"\d+", label))
                if number in source_numbers
            ))
            if sources:
                segments.append(Segment(piece, "claim", sources))
            else:
                # A lead-in such as "The files show:" asserts nothing itself.
                lead_in = piece.rstrip().endswith(":")
                segments.append(Segment(piece, "other" if lead_in else "unsourced", ()))
    return segments if any(part.kind == "claim" for part in segments) else []


def ask_next(identifiers: list[str]) -> list[str]:
    """Follow-up questions built from identifiers found in the cited files."""
    templates = (
        "Which files mention {}, and what do they say about it?",
        "What happened around {}, in time order?",
        "What else is connected to {}?",
    )
    return [template.format(value) for template, value in zip(templates, identifiers, strict=False)]
