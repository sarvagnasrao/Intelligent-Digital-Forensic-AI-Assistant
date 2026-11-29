"""P02-02: service-level safe bulk/folder intake and evidence lifecycle.

All fixtures use a throwaway config dir, a file-backed SQLite database and a
temporary evidence store. Every source is synthetic and every action is local;
no real case data, worker, Qdrant or Ollama service is involved.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture
def session(config_home, data_dir):
    from app.config import Config, save_config, set_data_dir
    from app.db import Base, load_all_models

    save_config(set_data_dir(Config(), data_dir))
    load_all_models()
    engine = create_engine(f"sqlite+pysqlite:///{(data_dir / 'bulk.db').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db_session:
        yield db_session
    engine.dispose()


@pytest.fixture
def service(session):
    from app.evidence.service import EvidenceService

    return EvidenceService(session)


@pytest.fixture
def case_user(session):
    from app.auth.models import Case, User

    user = User(username="bulk", email="bulk@example.test", password_hash="x", full_name="Bulk")
    session.add(user)
    session.commit()
    case = Case(case_id="C-BULK", title="Bulk case", created_by_id=user.id)
    session.add(case)
    session.commit()
    return case, user


def _source(tmp_path: Path, name: str, payload: bytes = b"synthetic") -> Path:
    path = tmp_path / name
    path.write_bytes(payload)
    return path


def _store(service, case_id: int) -> Path:
    return Path(service.config.worker.evidence_root_windows) / str(case_id)


def test_plan_groups_only_members_of_the_same_image_set(service, tmp_path):
    """Segment sets collapse to one item; unrelated files stay separate."""
    disk = [_source(tmp_path, "disk.001", b"one"), _source(tmp_path, "disk.002", b"two")]
    ewf = [_source(tmp_path, "image.E01", b"three"), _source(tmp_path, "image.E02", b"four")]
    note = _source(tmp_path, "disk.txt", b"not a segment")

    groups, issues = service.plan_intake([
        disk[1], note, ewf[1], disk[0], disk[1], ewf[0], note,
    ])

    assert len(issues) == 2  # the repeated .002 and .txt selections
    assert all(issue["status"] == "skipped" and "Duplicate" in issue["reason"]
               for issue in issues)
    assert [group.name for group in groups] == ["disk", "disk.txt", "image"]
    assert groups[0].source == disk[0]
    assert set(groups[0].members) == set(disk)
    assert groups[2].source == ewf[0]
    assert set(groups[2].members) == set(ewf)
    assert groups[1].members == (note,), "same stem is not enough to group files"


def test_plan_reports_incomplete_and_gapped_sets_before_any_write(service, session, case_user, tmp_path):
    from app.evidence.models import Evidence

    case, user = case_user
    later = _source(tmp_path, "late.002", b"orphan segment")
    first = _source(tmp_path, "gap.001", b"one")
    _source(tmp_path, "gap.003", b"three")
    ewf_first = _source(tmp_path, "img.E01", b"one")
    _source(tmp_path, "img.E03", b"three")

    groups, issues = service.plan_intake([later, first, ewf_first])
    assert groups == []
    assert len(issues) == 3
    assert all(issue["status"] == "failed" for issue in issues)
    assert any("first segment" in issue["reason"] for issue in issues)
    assert any("gap" in issue["reason"].lower() for issue in issues)
    assert any("EWF" in issue["reason"] for issue in issues)

    results = service.bulk_register(case.id, [later, first, ewf_first], registered_by=user)
    assert results["registered_count"] == 0
    assert results["failed_count"] == 3
    assert session.query(Evidence).count() == 0
    assert not _store(service, case.id).exists(), "a broken set copies nothing"
    assert later.read_bytes() == b"orphan segment"


def test_bulk_register_creates_one_record_per_group_with_explicit_results(service, session, case_user, tmp_path):
    from app.audit.models import AuditEvent
    from app.evidence.models import Evidence, EvidenceStatus

    case, user = case_user
    first = _source(tmp_path, "one.txt", b"one")
    second = _source(tmp_path, "two.txt", b"two")

    results = service.bulk_register(
        case.id, [str(first), str(second)], description="folder intake", registered_by=user
    )

    assert results["requested"] == 2
    assert results["groups"] == 2
    assert results["registered_count"] == 2
    assert results["skipped_count"] == results["failed_count"] == 0
    assert len(results["items"]) == 2
    assert [entry["status"] for entry in results["items"]] == ["registered", "registered"]
    records = session.query(Evidence).order_by(Evidence.id).all()
    assert [record.name for record in records] == ["one.txt", "two.txt"]
    assert [record.status for record in records] == [EvidenceStatus.REGISTERED] * 2
    for record in records:
        assert Path(record.stored_path).read_bytes() == Path(record.source_path).read_bytes()
        assert any(event.event_type == "bulk_intake_item" for event in record.custody_events)
    assert len([event for event in session.query(AuditEvent).all()
                if event.action == "bulk_register" and event.result == "success"]) == 2


def test_bulk_register_skips_repeated_and_already_registered_sources(service, session, case_user, tmp_path):
    from app.audit.models import AuditEvent
    from app.evidence.models import Evidence

    case, user = case_user
    already = _source(tmp_path, "already.txt", b"already")
    service.register_evidence(case.id, "already.txt", str(already), registered_by=user)
    session.commit()
    before = session.query(Evidence).count()
    fresh = _source(tmp_path, "fresh.txt", b"fresh")

    results = service.bulk_register(
        case.id,
        [str(already), str(fresh), str(tmp_path / "." / "fresh.txt"), str(already)],
        registered_by=user,
    )

    assert results["requested"] == 4
    assert results["groups"] == 2
    assert results["registered_count"] == 1
    assert results["skipped_count"] == 3
    skipped = results["skipped"]
    assert any("Already registered" in entry["detail"] for entry in skipped)
    assert len([entry for entry in skipped if "Duplicate selection" in entry["detail"]]) == 2
    assert session.query(Evidence).count() == before + 1
    assert len([event for event in session.query(AuditEvent).all()
                if event.action == "bulk_register" and event.result == "skipped"]) == 3
    assert already.read_bytes() == b"already" and fresh.read_bytes() == b"fresh"


def test_bulk_register_never_overwrites_an_existing_case_store_file(service, session, case_user, tmp_path):
    """A pre-existing destination blocks that item but not the whole batch."""
    from app.audit.models import AuditEvent
    from app.evidence.models import Evidence

    case, user = case_user
    segment = _source(tmp_path, "disk.001", b"one")
    _source(tmp_path, "disk.002", b"two")
    note = _source(tmp_path, "note.txt", b"note")
    store = _store(service, case.id)
    store.mkdir(parents=True, exist_ok=True)
    orphan = store / "E002.txt"
    orphan.write_bytes(b"do not overwrite me")

    results = service.bulk_register(
        case.id, [str(tmp_path / "disk.002"), str(segment), str(note)], registered_by=user
    )

    assert results["registered_count"] == 1
    assert results["failed_count"] == 1
    assert "already exists" in results["failed"][0]["detail"]
    assert orphan.read_bytes() == b"do not overwrite me"
    records = session.query(Evidence).all()
    assert len(records) == 1 and records[0].name == "disk"
    assert (store / "E001.001").is_file() and (store / "E001.002").is_file()
    assert any(event.action == "bulk_register" and event.result == "failure"
               for event in session.query(AuditEvent).all())


def test_bulk_register_reports_per_item_failure_and_preserves_success(service, session, case_user, tmp_path, monkeypatch):
    from app.audit.models import AuditEvent
    from app.evidence.models import Evidence

    case, user = case_user
    good = _source(tmp_path, "good.txt", b"good")
    bad = _source(tmp_path, "bad.txt", b"bad")
    original = service.register_evidence

    def flaky(*args, **kwargs):
        if str(kwargs["source_path"]).endswith("bad.txt"):
            raise OSError("simulated copy failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "register_evidence", flaky)
    results = service.bulk_register(case.id, [str(good), str(bad)], registered_by=user)

    assert results["registered_count"] == 1
    assert results["failed_count"] == 1
    assert results["failed"][0]["status"] == "failed"
    assert "simulated copy failure" in results["failed"][0]["detail"]
    assert session.query(Evidence).count() == 1
    assert Path(session.query(Evidence).one().stored_path).read_bytes() == b"good"
    assert good.read_bytes() == b"good" and bad.read_bytes() == b"bad"
    assert any(event.action == "bulk_register" and event.result == "failure"
               and event.error_message == "simulated copy failure"
               for event in session.query(AuditEvent).all())


def test_bulk_register_supports_managed_and_reference_only_copies(service, session, case_user, tmp_path):
    from app.evidence.service import EvidenceService

    case, user = case_user
    managed = [_source(tmp_path, "m1.txt", b"m1"), _source(tmp_path, "m2.txt", b"m2")]
    referenced = _source(tmp_path, "reference.txt", b"in place")

    copied = service.bulk_register(case.id, [str(p) for p in managed], registered_by=user)
    referenced_result = service.bulk_register(
        case.id, [str(referenced)], copy_to_store=False, registered_by=user
    )
    assert copied["registered_count"] == 2
    assert referenced_result["registered_count"] == 1

    states = {
        item.name: service.file_state(item)
        for item in service.get_evidence_by_case(case.id)
    }
    assert states == {
        "m1.txt": EvidenceService.STORED_PRESENT,
        "m2.txt": EvidenceService.STORED_PRESENT,
        "reference.txt": EvidenceService.STORED_REFERENCE,
    }
    assert referenced.read_bytes() == b"in place"


def test_known_hash_is_rejected_for_a_batch_and_kept_for_one_item(service, session, case_user, tmp_path):
    from app.evidence.models import Evidence, HashAlgorithm

    case, user = case_user
    first = _source(tmp_path, "h1.txt", b"hash one")
    second = _source(tmp_path, "h2.txt", b"hash two")

    with pytest.raises(ValueError, match="multiple items"):
        service.bulk_register(
            case.id, [str(first), str(second)], registered_by=user,
            reference_hashes={HashAlgorithm.SHA256: "0" * 64},
        )
    assert session.query(Evidence).count() == 0
    assert not _store(service, case.id).exists()

    result = service.bulk_register(
        case.id, [str(first)], registered_by=user,
        reference_hashes={HashAlgorithm.SHA256: "0" * 64},
    )
    assert result["registered_count"] == 1
    item = session.query(Evidence).one()
    assert item.status.value == "integrity_failed"
    registered = next(event for event in item.custody_events if event.event_type == "registered")
    assert json.loads(registered.metadata_json)["copy_integrity"] == "match"
    reference = next(
        entry for entry in item.hashes
        if entry.is_reference and entry.algorithm == HashAlgorithm.SHA256
    )
    assert reference.hash_value == "0" * 64 and reference.match_result is False
    assert Path(item.stored_path).is_file(), "a bag-hash mismatch does not delete the copy"


def test_bulk_registered_items_can_be_removed_and_returned_with_audit(service, session, case_user, tmp_path):
    from app.audit.models import AuditEvent
    from app.evidence.models import Evidence

    case, user = case_user
    files = [_source(tmp_path, "r1.txt", b"r1"), _source(tmp_path, "r2.txt", b"r2")]
    results = service.bulk_register(case.id, [str(p) for p in files], registered_by=user)
    records = session.query(Evidence).order_by(Evidence.id).all()
    copies = [Path(record.stored_path) for record in records]

    for record in records:
        assert service.remove_evidence(record.id, user, "wrong folder") is True
    session.commit()
    assert service.get_evidence_by_case(case.id) == []
    assert all(copy.is_file() for copy in copies), "removal keeps the files"
    assert len([event for event in session.query(AuditEvent).all()
                if event.action == "remove" and event.result == "success"]) == 2

    for record in records:
        assert service.return_evidence(record.id, user) is True
    session.commit()
    assert len(service.get_evidence_by_case(case.id)) == results["registered_count"] == 2
    assert all(copy.is_file() for copy in copies)
    assert len([event for event in session.query(AuditEvent).all()
                if event.action == "return" and event.result == "success"]) == 2


def test_bulk_items_report_missing_and_modified_state(service, session, case_user, tmp_path):
    from app.evidence.models import HashAlgorithm

    case, user = case_user
    missing = _source(tmp_path, "missing.txt", b"missing")
    modified = _source(tmp_path, "modified.txt", b"modified")
    service.bulk_register(case.id, [str(missing), str(modified)], registered_by=user)
    records = {item.name: item for item in service.get_evidence_by_case(case.id)}

    Path(records["missing.txt"].stored_path).unlink()
    assert service.file_state(records["missing.txt"]) == service.STORED_MISSING
    assert service.file_health(records["missing.txt"])["state"] == service.STORED_MISSING

    with Path(records["modified.txt"].stored_path).open("ab") as handle:
        handle.write(b"tampered")
    health = service.file_health(records["modified.txt"])
    assert health["state"] == service.STORED_MODIFIED
    assert "sha256" in health["detail"]
    assert records["modified.txt"].status.value == "registered", "health check is read-only"

    outcome = service.verify_integrity(records["modified.txt"].id, user)
    session.commit()
    assert outcome[HashAlgorithm.SHA256] is False
    assert records["modified.txt"].status.value == "integrity_failed"
    assert any(event.event_type == "verified" for event in records["modified.txt"].custody_events)


def test_identical_content_from_distinct_sources_is_flagged_not_merged(service, session, case_user, tmp_path):
    from app.audit.models import AuditEvent
    from app.evidence.models import Evidence

    case, user = case_user
    payload = b"identical bytes from two acquisitions"
    first = _source(tmp_path, "first.img", payload)
    second = _source(tmp_path, "second.img", payload)

    results = service.bulk_register(case.id, [str(first), str(second)], registered_by=user)
    records = session.query(Evidence).order_by(Evidence.id).all()
    assert results["registered_count"] == 2
    assert [record.evidence_id for record in records] == ["E001", "E002"]
    assert first.read_bytes() == second.read_bytes() == payload
    assert len({record.stored_path for record in records}) == 2

    second_item = [entry for entry in results["registered"]
                   if entry["evidence_id"] == "E002"][0]
    assert second_item["duplicate_of"] == "E001"
    flagged = next(event for event in records[1].custody_events
                   if event.event_type == "duplicate_content")
    assert json.loads(flagged.metadata_json)["duplicate_of"] == "E001"
    assert any(event.action == "bulk_register" and event.result == "success"
               and "E001" in (event.details_json or "")
               for event in session.query(AuditEvent).all())


def test_bulk_register_denies_read_only_users_and_archived_cases(service, session, case_user, tmp_path):
    from app.auth.models import UserRole
    from app.evidence.models import Evidence

    case, user = case_user
    source = _source(tmp_path, "denied.txt", b"denied")

    user.role = UserRole.READ_ONLY
    session.commit()
    with pytest.raises(PermissionError, match="Read-only"):
        service.bulk_register(case.id, [str(source)], registered_by=user)
    assert session.query(Evidence).count() == 0
    assert not _store(service, case.id).exists()

    user.role = UserRole.INVESTIGATOR
    case.archived_at = datetime.now(timezone.utc)
    session.commit()
    with pytest.raises(PermissionError, match="Archived"):
        service.bulk_register(case.id, [str(source)], registered_by=user)
    assert session.query(Evidence).count() == 0
    assert not _store(service, case.id).exists()


def test_bulk_register_with_no_paths_is_an_explicit_empty_result(service, session, case_user):
    from app.evidence.models import Evidence

    case, user = case_user
    results = service.bulk_register(case.id, [], registered_by=user)
    assert results["requested"] == 0 and results["groups"] == 0
    assert results["items"] == []
    assert results["registered_count"] == results["skipped_count"] == results["failed_count"] == 0
    assert session.query(Evidence).count() == 0


def test_commit_failure_does_not_leave_an_orphaned_copy(
    service, session, case_user, tmp_path, monkeypatch
):
    """A commit failure after registration must remove only the new copy."""
    case, user = case_user
    source = _source(tmp_path, "orphan.txt")
    store = _store(service, case.id)
    store.mkdir(parents=True, exist_ok=True)

    real_commit = session.commit
    state = {"failed": False}

    def fail_first_commit():
        if not state["failed"]:
            state["failed"] = True
            raise RuntimeError("simulated commit failure")
        return real_commit()

    monkeypatch.setattr(session, "commit", fail_first_commit)
    results = service.bulk_register(
        case.id, [str(source)], registered_by=user, copy_to_store=True
    )

    assert results["failed_count"] == 1 and results["registered_count"] == 0
    assert not list(store.iterdir()), "failed registration left an orphan copy"
    assert source.exists(), "the original source must never be touched"


def test_links_and_reparse_points_are_explicitly_excluded(tmp_path, monkeypatch):
    """A link is never followed at intake; the exclusion is reported."""
    from app.evidence.service import EvidenceService

    real = tmp_path / "real.txt"
    link = tmp_path / "link.txt"
    real.write_bytes(b"synthetic")
    link.write_bytes(b"synthetic")
    original = EvidenceService._is_link
    monkeypatch.setattr(
        EvidenceService, "_is_link",
        staticmethod(lambda path: path == link or original(path)),
    )

    groups, issues = EvidenceService.plan_intake([str(real), str(link)])

    assert [str(group.source) for group in groups] == [str(real)]
    assert any("Links and reparse points" in issue["reason"] for issue in issues)
    assert link.exists(), "intake must never unlink a source"
