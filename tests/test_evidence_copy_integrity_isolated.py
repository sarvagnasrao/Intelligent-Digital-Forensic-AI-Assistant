"""P01-04: independent source/destination hashing at evidence intake.

With ``copy_to_store=True`` the source is hashed before the copy, the stored
destination is hashed independently, and the source is hashed again after the
copy. Registration only succeeds when all three agree. A mismatch is recorded
as ``INTEGRITY_FAILED`` with custody/audit entries, removes only the copy just
created, and never writes to the original acquisition file.

Every fixture uses a throwaway config dir, SQLite file and evidence store, so
no real case data is touched (QT_QPA_PLATFORM=offscreen is set in conftest.py).
"""
from __future__ import annotations

import hashlib
import json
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
    engine = create_engine(f"sqlite+pysqlite:///{(data_dir / 'evidence.db').as_posix()}")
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

    user = User(username="t", email="t@example.test", password_hash="x", full_name="T")
    session.add(user)
    session.commit()
    case = Case(case_id="C-1", title="Case", created_by_id=user.id)
    session.add(case)
    session.commit()
    return case, user


def _dest_in_store(service, path) -> bool:
    root = Path(service.config.worker.evidence_root_windows).resolve()
    return root in Path(path).resolve().parents


def test_faithful_copy_records_independent_digests_and_verifies(
    service, session, case_user, tmp_path
):
    from app.evidence.models import EvidenceStatus, HashAlgorithm

    case, user = case_user
    source = tmp_path / "faithful.dd"
    payload = b"independent digest payload" * 10
    source.write_bytes(payload)

    evidence = service.register_evidence(
        case.id, "faithful.dd", str(source), registered_by=user, copy_to_store=True
    )
    session.commit()

    assert evidence.status == EvidenceStatus.REGISTERED
    assert evidence.stored_path and Path(evidence.stored_path).is_file()
    assert Path(evidence.stored_path).read_bytes() == payload
    assert source.read_bytes() == payload, "the original is never altered"

    registered = next(e for e in evidence.custody_events if e.event_type == "registered")
    meta = json.loads(registered.metadata_json)
    expected = hashlib.sha256(payload).hexdigest()
    assert meta["copy_to_store"] is True
    assert meta["copy_integrity"] == "match"
    assert meta["source_hashes"]["sha256"] == expected
    assert meta["destination_hashes"]["sha256"] == expected

    # The baseline comes from the independent source digest, and later
    # verification of the stored copy still passes.
    reference = next(
        h for h in evidence.hashes
        if h.is_reference and h.algorithm == HashAlgorithm.SHA256
    )
    assert reference.hash_value == expected
    assert service.verify_integrity(evidence.id, user)[HashAlgorithm.SHA256] is True
    session.commit()
    assert not any(
        e.event_type == "copy_integrity_failed" for e in evidence.custody_events
    )


def test_corrupt_destination_is_rejected_and_new_copy_removed(
    service, session, case_user, tmp_path, monkeypatch
):
    import json as _json

    from app.audit.models import AuditEvent
    from app.evidence.models import EvidenceStatus, HashAlgorithm

    case, user = case_user
    source = tmp_path / "corrupt.dd"
    source.write_bytes(b"good bytes")

    original = service._calculate_hashes

    def wrong_destination(path, algorithms, callback=None):
        values = original(path, algorithms, callback)
        if _dest_in_store(service, path):
            return {
                algo: ("0" * 64 if algo == HashAlgorithm.SHA256 else value)
                for algo, value in values.items()
            }
        return values

    monkeypatch.setattr(service, "_calculate_hashes", wrong_destination)

    evidence = service.register_evidence(
        case.id, "corrupt.dd", str(source), registered_by=user, copy_to_store=True
    )
    session.commit()

    assert evidence.status == EvidenceStatus.INTEGRITY_FAILED
    assert not Path(evidence.stored_path).exists(), "only the new copy is cleaned"
    assert source.read_bytes() == b"good bytes"

    failed = next(
        e for e in evidence.custody_events if e.event_type == "copy_integrity_failed"
    )
    meta = _json.loads(failed.metadata_json)
    assert meta["reason"] == "digest_mismatch"
    assert "sha256" in meta["mismatched_algorithms"]
    assert meta["source_hashes"]["sha256"] != meta["destination_hashes"]["sha256"]
    assert any(
        event.action == "copy_integrity_failed"
        and event.result == "failure"
        and event.target_id == evidence.id
        for event in session.query(AuditEvent).all()
    )


def test_source_mutated_during_copy_is_detected_and_cleaned(
    service, session, case_user, tmp_path
):
    from app.evidence.models import EvidenceStatus

    case, user = case_user
    source = tmp_path / "mutable.dd"
    source.write_bytes(b"A" * 2048)
    mutated = {"done": False}

    def mutate_mid_copy(message, current, total):
        if "Copying" in message and not mutated["done"]:
            mutated["done"] = True
            source.write_bytes(b"B" * 2048)

    evidence = service.register_evidence(
        case.id, "mutable.dd", str(source), registered_by=user,
        copy_to_store=True, progress_callback=mutate_mid_copy,
    )
    session.commit()

    assert mutated["done"], "the test must actually mutate during the copy"
    assert evidence.status == EvidenceStatus.INTEGRITY_FAILED
    assert not Path(evidence.stored_path).exists()
    assert source.read_bytes() == b"B" * 2048, "the test mutated it; the service never did"

    failed = next(
        e for e in evidence.custody_events if e.event_type == "copy_integrity_failed"
    )
    # The source was replaced mid-copy while the copy kept the old bytes, so
    # the independent source and destination digests do not agree.
    meta = json.loads(failed.metadata_json)
    assert meta["reason"] == "digest_mismatch"
    assert meta["source_hashes"]["sha256"] != meta["destination_hashes"]["sha256"]


def test_segment_content_changed_mid_copy_is_detected_and_cleaned(
    service, session, case_user, tmp_path
):
    from app.evidence.models import EvidenceStatus

    case, user = case_user
    first = tmp_path / "split.001"
    second = tmp_path / "split.002"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    mutated = {"done": False}

    def mutate_second_segment(message, current, total):
        if "Copying image segment 2/2" in message and not mutated["done"]:
            mutated["done"] = True
            second.write_bytes(b"CHANGED-SEGMENT")

    evidence = service.register_evidence(
        case.id, "split", str(first), registered_by=user,
        copy_to_store=True, progress_callback=mutate_second_segment,
    )
    session.commit()

    assert mutated["done"]
    assert evidence.status == EvidenceStatus.INTEGRITY_FAILED
    destination = Path(evidence.stored_path)
    assert not destination.exists()
    assert not destination.with_suffix(".002").exists(), "all new segments are cleaned"
    assert first.read_bytes() == b"one"
    assert second.read_bytes() == b"CHANGED-SEGMENT"

    failed = next(
        e for e in evidence.custody_events if e.event_type == "copy_integrity_failed"
    )
    # The source changed while its second segment was being read, so the copy
    # ended up with mixed bytes: the independent digest comparison catches it.
    meta = json.loads(failed.metadata_json)
    assert meta["reason"] == "digest_mismatch"
    assert "sha256" in meta["mismatched_algorithms"]
    assert meta["source_hashes"]["sha256"] != meta["destination_hashes"]["sha256"]


def test_failed_registration_preserves_existing_evidence_and_history(
    service, session, case_user, tmp_path, monkeypatch
):
    from app.audit.models import AuditEvent
    from app.evidence.models import EvidenceStatus, HashAlgorithm

    case, user = case_user
    good_source = tmp_path / "good.dd"
    good_source.write_bytes(b"good")
    good = service.register_evidence(
        case.id, "good.dd", str(good_source), registered_by=user, copy_to_store=True
    )
    session.commit()
    assert service.verify_integrity(good.id, user)[HashAlgorithm.SHA256] is True
    session.commit()

    good_reference = next(
        h for h in good.hashes
        if h.is_reference and h.algorithm == HashAlgorithm.SHA256
    )
    verified_at_before = good_reference.verified_at
    custody_count_before = len(good.custody_events)
    good_copy = Path(good.stored_path)

    bad_source = tmp_path / "bad.dd"
    bad_source.write_bytes(b"bad")
    original = service._calculate_hashes

    def wrong_destination(path, algorithms, callback=None):
        values = original(path, algorithms, callback)
        if _dest_in_store(service, path):
            return {
                algo: ("f" * 64 if algo == HashAlgorithm.SHA256 else value)
                for algo, value in values.items()
            }
        return values

    monkeypatch.setattr(service, "_calculate_hashes", wrong_destination)
    bad = service.register_evidence(
        case.id, "bad.dd", str(bad_source), registered_by=user, copy_to_store=True
    )
    session.commit()

    assert bad.status == EvidenceStatus.INTEGRITY_FAILED
    assert not Path(bad.stored_path).exists()
    assert any(
        event.action == "copy_integrity_failed" and event.target_id == bad.id
        for event in session.query(AuditEvent).all()
    )

    # Previously verified evidence is untouched: file, status, verification
    # timestamp and custody history all remain exactly as they were.
    session.refresh(good)
    assert good_copy.is_file() and good_copy.read_bytes() == b"good"
    assert good_source.read_bytes() == b"good"
    assert good.status == EvidenceStatus.INTEGRITY_VERIFIED
    good_reference_after = next(
        h for h in good.hashes
        if h.is_reference and h.algorithm == HashAlgorithm.SHA256
    )
    assert good_reference_after.verified_at == verified_at_before
    assert len(good.custody_events) == custody_count_before


def test_reference_only_intake_keeps_its_existing_behaviour(
    service, session, case_user, tmp_path
):
    from app.evidence.models import HashAlgorithm

    case, user = case_user
    source = tmp_path / "reference.dd"
    source.write_bytes(b"reference")

    evidence = service.register_evidence(
        case.id, "reference.dd", str(source), registered_by=user, copy_to_store=False
    )
    session.commit()

    assert evidence.stored_path is None
    assert evidence.status.value == "registered"
    registered = next(e for e in evidence.custody_events if e.event_type == "registered")
    meta = json.loads(registered.metadata_json)
    assert meta["copy_to_store"] is False
    assert "source_hashes" not in meta
    assert service.verify_integrity(evidence.id, user)[HashAlgorithm.SHA256] is True
