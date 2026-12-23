"""Lets an investigator's question go ahead of background use of the local model.

A local model answers one request at a time, so a question asked while the
analysis queue is reading documents used to wait behind all of them.
"""
from __future__ import annotations

import threading

_lock = threading.Lock()
_waiting = 0


def begin_question() -> None:
    global _waiting
    with _lock:
        _waiting += 1


def end_question() -> None:
    global _waiting
    with _lock:
        _waiting = max(0, _waiting - 1)


def question_active() -> bool:
    return _waiting > 0
