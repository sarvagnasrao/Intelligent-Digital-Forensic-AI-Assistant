"""File dialogs open where the investigator last worked, not in the install folder."""
from pathlib import Path

from app.ui import file_dialogs


def test_save_starts_in_the_last_used_folder(tmp_path, monkeypatch):
    seen = []

    class _Dialog:
        @staticmethod
        def getSaveFileName(parent, caption, start, flt):
            seen.append(start)
            return str(tmp_path / "out.csv"), flt

    monkeypatch.setattr(file_dialogs, "QFileDialog", _Dialog)
    monkeypatch.setattr(file_dialogs, "_last_dir", None)

    file_dialogs.save_file(None, "Export", "cases.csv", "CSV (*.csv)")
    file_dialogs.save_file(None, "Export", "cases.csv", "CSV (*.csv)")

    assert Path(seen[0]).name == "cases.csv"
    assert Path(seen[0]).parent in {Path.home() / "Documents", Path.home()}
    assert Path(seen[1]) == tmp_path / "cases.csv"
