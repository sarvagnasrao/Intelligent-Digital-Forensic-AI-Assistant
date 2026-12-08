"""One file that cannot be parsed must not end the examination."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

import worker.main as worker


@pytest.fixture
def two_files(monkeypatch):
    constants = SimpleNamespace(
        TSK_FS_META_FLAG_ALLOC=1, TSK_FS_META_TYPE_REG=2, TSK_FS_META_TYPE_DIR=3
    )

    def entry(name, inode):
        meta = SimpleNamespace(
            flags=1, type=2, addr=inode, size=4, mtime=0, atime=0, ctime=0, crtime=0
        )
        return SimpleNamespace(info=SimpleNamespace(name=SimpleNamespace(name=name), meta=meta))

    class File:
        def read_random(self, offset, size):
            return b"data"[offset:offset + size]

    entries = [entry(b"bad.txt", 1), entry(b"good.txt", 2)]
    fs = SimpleNamespace(open_dir=lambda **kw: entries, open_meta=lambda **kw: File())
    monkeypatch.setattr(worker, "pytsk3", constants)
    monkeypatch.setattr(worker, "_fs_info", fs)


def extractor_that_raises(error):
    calls = []

    def extract(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise error
        return "readable"

    return extract


def test_a_parser_error_is_recorded_and_the_scan_continues(two_files, monkeypatch):
    broken = extractor_that_raises(ValueError("bad zip"))
    monkeypatch.setattr(worker, "extract_text_content", broken)

    bad, good = worker.walk_and_extract_artifacts("unused.img")

    assert bad["extraction_status"] == "error"
    assert "bad zip" in bad["read_error"]
    assert bad["content_hash"] == hashlib.sha256(b"data").hexdigest()
    assert good["content_text"] == "readable"


def test_cancellation_still_stops_the_scan(two_files, monkeypatch):
    monkeypatch.setattr(
        worker, "extract_text_content", extractor_that_raises(worker.ScanCancelled("stop"))
    )

    with pytest.raises(worker.ScanCancelled):
        worker.walk_and_extract_artifacts("unused.img")
