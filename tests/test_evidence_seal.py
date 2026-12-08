"""What the case seal may claim about the evidence."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.evidence.models import EvidenceHash, EvidenceStatus, HashAlgorithm
from app.evidence.service import EvidenceService, HashState

EARLIER = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)


@pytest.fixture
def factory(case_factory):
    return case_factory()


def _hash(factory, evidence, verified=None, match=None):
    factory.session.add(EvidenceHash(
        evidence_id=evidence.id, algorithm=HashAlgorithm.SHA256, hash_value="a" * 64,
        is_reference=True, calculated_by_id=factory.user.id,
        verified_at=verified, match_result=match,
    ))
    factory.session.commit()
    factory.session.expire(evidence, ["hashes"])


def _verified(factory, name="disk.E01", when=EARLIER):
    evidence = factory.evidence(name)
    _hash(factory, evidence, verified=when, match=True)
    return evidence


def _seal(factory):
    return EvidenceService(factory.session).seal_state(factory.case.id)


def test_no_evidence(factory):
    seal = _seal(factory)
    assert (seal.state, seal.text, seal.tone) == (HashState.NONE, "No evidence yet", "neutral")


def test_deleted_file_is_missing(factory):
    evidence = _verified(factory)
    Path(evidence.stored_path).unlink()
    seal = _seal(factory)
    assert (seal.state, seal.text, seal.tone) == (HashState.MISSING, "Evidence file missing", "bad")


@pytest.mark.parametrize("gone", [".002", ".003"])
def test_segmented_image_with_a_lost_part_is_missing(factory, gone):
    evidence = _verified(factory, name="disk.001")
    first = Path(evidence.stored_path)
    for suffix in (".002", ".003"):
        first.with_suffix(suffix).write_bytes(b"x" * 64)
    evidence.size_bytes = 192
    factory.session.commit()
    assert _seal(factory).state is HashState.MATCHES
    first.with_suffix(gone).unlink()
    assert _seal(factory).state is HashState.MISSING


@pytest.mark.parametrize("by_status", [True, False])
def test_mismatch(factory, by_status):
    evidence = factory.evidence(status=EvidenceStatus.INTEGRITY_FAILED if by_status else None)
    _hash(factory, evidence, verified=EARLIER, match=None if by_status else False)
    seal = _seal(factory)
    assert (seal.state, seal.text, seal.tone) == (HashState.MISMATCH, "Hash mismatch", "bad")


def test_unverified_items_are_counted(factory):
    _verified(factory)
    _hash(factory, factory.evidence("two.E01"))
    seal = _seal(factory)
    assert (seal.state, seal.text, seal.tone) == (HashState.UNVERIFIED, "1 item not verified", "neutral")
    factory.evidence("three.E01")
    assert _seal(factory).text == "2 items not verified"


def test_reference_hash_without_verification_never_matches(factory):
    evidence = factory.evidence()
    _hash(factory, evidence)
    assert EvidenceService(factory.session).hash_state(evidence) is HashState.UNVERIFIED


def test_all_verified_reports_the_oldest_check(factory):
    _verified(factory, when=EARLIER + timedelta(days=2))
    _verified(factory, "two.E01", when=EARLIER)
    seal = _seal(factory)
    assert (seal.state, seal.text, seal.tone) == (HashState.MATCHES, "Evidence hash matches", "good")
    assert seal.oldest_verified.replace(tzinfo=UTC) == EARLIER


def test_removed_evidence_is_ignored_and_missing_beats_mismatch(factory):
    removed = factory.evidence("gone.E01", stored=False)
    removed.removed_at = EARLIER
    factory.session.commit()
    assert _seal(factory).state is HashState.NONE
    factory.evidence("bad.E01", status=EvidenceStatus.INTEGRITY_FAILED)
    assert _seal(factory).state is HashState.MISMATCH
    factory.evidence("lost.E01", stored=False)
    assert _seal(factory).state is HashState.MISSING
