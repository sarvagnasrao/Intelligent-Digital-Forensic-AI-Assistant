"""Different files that share a path must never overwrite one another."""
from __future__ import annotations

import json

from tests.test_artifact_records import create, records, session  # noqa: F401


def row(content, **extra):
    return {
        "name": "a.txt", "path": "/a.txt", "artifact_type": "file",
        "inode": 10, "deleted": False, "content_text": content,
        "content_hash": content, **extra,
    }


def texts(artifacts):
    return [artifact.content_text for artifact in artifacts]


def test_same_path_in_two_partitions_keeps_both(session, records):  # noqa: F811
    create(session, *records, {"files": [row("one")], "partition_offset": 2048})
    stored = create(session, *records, {"files": [row("two")], "partition_offset": 4096})

    assert texts(stored) == ["one", "two"]


def test_deleted_entry_does_not_replace_the_live_file(session, records):  # noqa: F811
    stored = create(session, *records, {"files": [
        row("live"), row(None, deleted=True, inode=11),
    ]})

    assert texts(stored) == ["live", None]


def test_two_deleted_entries_at_one_path_are_both_kept(session, records):  # noqa: F811
    stored = create(session, *records, {"files": [
        row("first", deleted=True, inode=11), row("second", deleted=True, inode=12),
    ]})

    assert texts(stored) == ["first", "second"]


def test_rerunning_the_same_scan_adds_nothing(session, records):  # noqa: F811
    data = {"files": [row("live"), row("gone", deleted=True, inode=11)],
            "partition_offset": 2048}
    create(session, *records, data)
    stored = create(session, *records, data)

    assert texts(stored) == ["live", "gone"]


def test_row_without_a_recorded_partition_is_updated_once(session, records):  # noqa: F811
    stored = create(session, *records, {"files": [row("old")]})
    metadata = json.loads(stored[0].metadata_json)
    del metadata["partition_offset"]
    stored[0].metadata_json = json.dumps(metadata)
    session.commit()

    updated = create(session, *records, {"files": [row("new")], "partition_offset": 2048})
    other = create(session, *records, {"files": [row("other")], "partition_offset": 4096})

    assert texts(updated) == ["new"]
    assert texts(other) == ["new", "other"]
