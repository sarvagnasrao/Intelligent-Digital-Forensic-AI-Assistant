"""Putting files on a finding straight from the Files page."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.audit.models import AuditEvent
from app.auth.models import Case, User, UserRole
from app.findings.models import Finding, FindingArtifactLink, FindingStatus
from app.findings.service import FindingService
from app.ui.add_to_finding import NEW_FINDING, AddToFindingDialog


@pytest.fixture
def case(case_factory):
    factory = case_factory()
    factory.disk = factory.evidence("disk.dd")
    factory.first = factory.artifact(factory.disk, "a.txt", "one")
    factory.second = factory.artifact(factory.disk, "b.txt", "two")
    factory.service = FindingService(factory.session)
    factory.draft = factory.service.create_finding(
        factory.case.id, "Payment trail", "d", factory.user
    )
    factory.session.commit()
    return factory


def links(case):
    return list(case.session.scalars(select(FindingArtifactLink)))


def link_events(case):
    return list(case.session.scalars(
        select(AuditEvent).where(AuditEvent.action == "link_artifact")
    ))


def reader(case):
    user = User(
        username="reader", email="r@example.test", password_hash="x",
        full_name="Reader", role=UserRole.READ_ONLY,
    )
    case.session.add(user)
    case.session.commit()
    return user


def test_adds_every_file_with_its_relevance_and_audits_each(case):
    added = case.service.add_sources(
        case.draft.id, [case.first.id, case.second.id], "contradicts", case.user
    )
    assert added == 2
    assert [link.relevance for link in links(case)] == ["contradicts", "contradicts"]
    assert len(link_events(case)) == 2


def test_an_already_linked_file_is_skipped(case):
    case.service.add_sources(case.draft.id, [case.first.id], "supports", case.user)
    added = case.service.add_sources(
        case.draft.id, [case.first.id, case.second.id, case.second.id], "supports", case.user
    )
    assert added == 1
    assert len(links(case)) == 2


def test_adding_to_a_reviewed_finding_reopens_it(case):
    case.service.add_sources(case.draft.id, [case.first.id], "supports", case.user)
    case.service.verify_finding(case.draft.id, case.user, "ok")
    case.service.add_sources(case.draft.id, [case.second.id], "supports", case.user)
    assert case.draft.status == FindingStatus.DRAFT
    assert case.draft.verified_at is None


def test_an_identity_hypothesis_is_refused(case):
    identity = case.service.create_finding(
        case.case.id, "Identity hypothesis (unverified)", "d", case.user
    )
    case.session.commit()
    with pytest.raises(ValueError, match="Identity"):
        case.service.add_sources(identity.id, [case.first.id], "supports", case.user)
    assert links(case) == []
    assert identity not in case.service.draft_targets(case.case.id)
    assert case.draft in case.service.draft_targets(case.case.id)


@pytest.mark.parametrize("problem", ["removed evidence", "another case", "bad relevance"])
def test_one_bad_entry_means_nothing_is_written(case, problem):
    relevance = "supports"
    bad = case.second
    if problem == "removed evidence":
        gone = case.evidence("gone.dd")
        bad = case.artifact(gone, "gone.txt")
        gone.removed_at = datetime.now(UTC)
    elif problem == "another case":
        other = Case(case_id="CASE-2", title="Other", created_by_id=case.user.id)
        case.session.add(other)
        case.session.commit()
        bad.case_id = other.id
    else:
        relevance = "proves"
    case.session.commit()
    with pytest.raises(ValueError, match="same case|Unknown relevance"):
        case.service.add_sources(case.draft.id, [case.first.id, bad.id], relevance, case.user)
    assert links(case) == []
    assert link_events(case) == []


def test_a_read_only_user_writes_nothing(case):
    with pytest.raises(PermissionError):
        case.service.add_sources(case.draft.id, [case.first.id], "supports", reader(case))
    assert links(case) == []


def dialog_for(case, files, user=None):
    return AddToFindingDialog(
        case.service, case.case.id, files, user or case.user
    )


def test_dialog_offers_drafts_and_a_new_finding(qt_app, case):
    done = case.service.create_finding(case.case.id, "Closed", "d", case.user)
    done.status = FindingStatus.REJECTED
    case.session.commit()
    dialog = dialog_for(case, [case.first, case.second])
    targets = [dialog.target.itemText(i) for i in range(dialog.target.count())]
    assert targets == [NEW_FINDING, f"{case.draft.finding_id}: Payment trail"]
    choices = [dialog.relevance.itemData(i) for i in range(dialog.relevance.count())]
    assert choices == ["supports", "contradicts", "contextual"]
    listed = [dialog.files.item(i).text() for i in range(dialog.files.count())]
    assert listed == ["a.txt", "b.txt"]
    dialog.close()


def test_new_finding_needs_a_title(qt_app, case):
    dialog = dialog_for(case, [case.first])
    dialog.accept()
    assert dialog.result() != dialog.DialogCode.Accepted
    assert "title" in dialog.message.text()
    assert links(case) == []

    dialog.title_edit.setText("Beacon traffic")
    dialog.accept()
    assert dialog.result() == dialog.DialogCode.Accepted
    assert dialog.added == 1
    case.session.rollback()  # accepted means it is already committed
    made = case.session.scalar(select(Finding).where(Finding.title == "Beacon traffic"))
    assert made.status == FindingStatus.DRAFT
    assert [link.finding_id for link in links(case)] == [made.id]


def test_dialog_tells_a_read_only_user_plainly(qt_app, case):
    dialog = dialog_for(case, [case.first], reader(case))
    dialog.target.setCurrentIndex(1)
    dialog.accept()
    assert dialog.result() != dialog.DialogCode.Accepted
    assert "write access" in dialog.message.text()
    assert links(case) == []
    dialog.close()


def test_files_page_signal_opens_the_dialog_in_the_shell(qt_app, case, monkeypatch):
    from app.ui import add_to_finding
    from app.ui.main_window import CaseShell

    opened = []

    class Stub:
        def __init__(self, service, case_id, artifacts, user, parent=None):
            opened.append((case_id, [a.id for a in artifacts], user))

        def exec(self):
            return 0

    monkeypatch.setattr(add_to_finding, "AddToFindingDialog", Stub)
    shell = SimpleNamespace(
        _finding_service=case.service,
        _case_context=SimpleNamespace(case_id=case.case.id),
        nav=SimpleNamespace(get_current_user=lambda: case.user),
    )
    CaseShell._add_to_finding(shell, [case.first.id])
    assert opened == [(case.case.id, [case.first.id], case.user)]
