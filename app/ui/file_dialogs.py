"""File dialogs that open where the investigator last worked.

Qt opens a bare dialog in the process folder, which for IDFA is its own install
directory. These wrappers start in the last folder used, or Documents on first
use, and otherwise behave exactly like the QFileDialog statics they call.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFileDialog

_last_dir: Path | None = None


def _start_dir() -> Path:
    if _last_dir is not None and _last_dir.is_dir():
        return _last_dir
    documents = Path.home() / "Documents"
    return documents if documents.is_dir() else Path.home()


def _remember(path: str) -> None:
    global _last_dir
    if path:
        chosen = Path(path)
        _last_dir = chosen if chosen.is_dir() else chosen.parent


def _with_start(name: str) -> str:
    # A name that is already a path is the caller's choice; keep it.
    return name if Path(name).is_absolute() else str(_start_dir() / name)


def save_file(parent, caption: str, name: str, file_filter: str):
    path, selected = QFileDialog.getSaveFileName(parent, caption, _with_start(name), file_filter)
    _remember(path)
    return path, selected


def open_file(parent, caption: str, directory: str, file_filter: str):
    start = directory or str(_start_dir())
    path, selected = QFileDialog.getOpenFileName(parent, caption, start, file_filter)
    _remember(path)
    return path, selected


def choose_folder(parent, caption: str) -> str:
    folder = QFileDialog.getExistingDirectory(parent, caption, str(_start_dir()))
    _remember(folder)
    return folder
