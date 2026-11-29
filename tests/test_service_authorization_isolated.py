"""Service-boundary authorization for owned auth/case services.

Synthetic, in-memory data only. The shared conftest points configuration at a
throwaway directory; these tests never touch a real case database or casework.
"""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.auth.models import Case, User, UserRole
from app.auth.service import AuthService, verify_password
from app.cases.service import CaseService
from app.db import Base, load_all_models
from app.findings.models import Finding, FindingStatus
from app.reports.models import Report, ReportStatus


@pytest.fixture
def isolated_services():
    load_all_models()
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            admin = User(
                username="admin", email="admin@synthetic.test", password_hash="hash",
                full_name="Admin", role=UserRole.ADMIN, is_active=True,
            )
            second_admin = User(
                username="admin2", email="admin2@synthetic.test", password_hash="hash",
                full_name="Second Admin", role=UserRole.ADMIN, is_active=True,
            )
            owner = User(
                username="owner", email="owner@synthetic.test", password_hash="hash",
                full_name="Owner", role=UserRole.INVESTIGATOR, is_active=True,
            )
            outsider = User(
                username="outsider", email="outsider@synthetic.test", password_hash="hash",
                full_name="Outsider", role=UserRole.INVESTIGATOR, is_active=True,
            )
            reader = User(
                username="reader", email="reader@synthetic.test", password_hash="hash",
                full_name="Reader", role=UserRole.READ_ONLY, is_active=True,
            )
            inactive = User(
                username="inactive", email="inactive@synthetic.test", password_hash="hash",
                full_name="Inactive", role=UserRole.ADMIN, is_active=False,
            )
            session.add_all([admin, second_admin, owner, outsider, reader, inactive])
            session.flush()

            case_a = Case(
                case_id="CASE-A-SYNTHETIC", title="Case A", created_by_id=owner.id,
                assignee_id=owner.id, status="open",
            )
            case_b = Case(
                case_id="CASE-B-SYNTHETIC", title="Case B", created_by_id=outsider.id,
                assignee_id=outsider.id, status="open",
            )
            archived = Case(
                case_id="CASE-ARCHIVED-SYNTHETIC", title="Archived", created_by_id=owner.id,
                status="closed",
            )
            session.add_all([case_a, case_b, archived])
            session.flush()
            archived.archived_at = datetime.now(UTC)

            # Synthetic report/finding rows make the gated overview assertion
            # meaningful: the two cases deliberately have different counts.
            session.add_all([
                Finding(
                    case_id=case_a.id, finding_id="F-A1", title="Finding A",
                    description="synthetic", status=FindingStatus.DRAFT,
                    created_by_id=owner.id,
                ),
                Finding(
                    case_id=case_b.id, finding_id="F-B1", title="Finding B",
                    description="synthetic", status=FindingStatus.VERIFIED,
                    created_by_id=outsider.id,
                ),
                Report(
                    case_id=case_a.id, report_id="R-A1", title="Report A",
                    status=ReportStatus.COMPLETED, generated_by_id=owner.id,
                ),
                Report(
                    case_id=case_b.id, report_id="R-B1", title="Report B",
                    status=ReportStatus.GENERATING, generated_by_id=outsider.id,
                ),
            ])
            session.commit()
            yield SimpleNamespace(
                session=session, admin=admin, second_admin=second_admin, owner=owner,
                outsider=outsider, reader=reader, inactive=inactive,
                case_a=case_a, case_b=case_b, archived=archived,
                auth=AuthService(session), cases=CaseService(session),
            )
    finally:
        engine.dispose()


def _forged(user: User, role: UserRole = UserRole.ADMIN) -> User:
    """Detached object claiming privileges that the database does not grant."""
    return User(id=user.id, username=user.username, email=user.email,
                password_hash="x", full_name="Forged", role=role, is_active=True)


def test_update_case_requires_persisted_actor_with_write_access(isolated_services):
    s = isolated_services
    denied = (None, s.outsider, s.reader, s.inactive, _forged(s.reader))
    for actor in denied:
        with pytest.raises(PermissionError):
            s.cases.update_case(s.case_a.id, title="Bypass", actor=actor)
        s.session.expire_all()
        assert s.session.get(Case, s.case_a.id).title == "Case A"

    for actor in (s.owner, s.admin):
        assert s.cases.update_case(s.case_a.id, title="Allowed", actor=actor) is not None
        s.session.expire_all()
        assert s.session.get(Case, s.case_a.id).title == "Allowed"
        s.cases.update_case(s.case_a.id, title="Case A", actor=actor)
        s.session.expire_all()

    # Archived cases remain read-only even for an administrator.
    with pytest.raises(PermissionError, match="read-only"):
        s.cases.update_case(s.archived.id, title="Nope", actor=s.admin)
    with pytest.raises(PermissionError, match="read-only"):
        s.cases.update_case(s.archived.id, title="Nope")


def test_case_reads_deny_cross_case_and_actorless_bypass(isolated_services):
    s = isolated_services
    denied = (None, s.outsider, s.reader, s.inactive, _forged(s.reader))
    for actor in denied:
        with pytest.raises(PermissionError):
            s.cases.get_case_by_id(s.case_a.id, actor=actor)
        with pytest.raises(PermissionError):
            s.cases.get_case_by_case_id("CASE-A-SYNTHETIC", actor=actor)
        with pytest.raises(PermissionError):
            s.cases.get_case_overview(s.case_a.id, actor=actor)

    assert s.cases.get_case_by_id(s.case_a.id, actor=s.owner).id == s.case_a.id
    assert s.cases.get_case_by_case_id(
        "CASE-A-SYNTHETIC", actor=s.admin
    ).id == s.case_a.id
    assert s.cases.get_case_by_id(999_999, actor=s.admin) is None
    assert s.cases.get_case_by_case_id("MISSING", actor=s.admin) is None
    # Archived cases are not part of ordinary active-case reads.
    with pytest.raises(PermissionError):
        s.cases.get_case_overview(s.archived.id, actor=s.admin)


def test_overview_aggregates_only_the_authorized_case(isolated_services):
    s = isolated_services
    overview_a = s.cases.get_case_overview(s.case_a.id, actor=s.owner)
    overview_b = s.cases.get_case_overview(s.case_b.id, actor=s.admin)

    assert overview_a["stats"]["findings_review"] == 1
    assert overview_a["stats"]["findings_verified"] == 0
    assert overview_a["stats"]["reports"] == 1
    assert overview_b["stats"]["findings_review"] == 0
    assert overview_b["stats"]["findings_verified"] == 1
    assert overview_b["stats"]["reports"] == 0

    # A stale/forged role must not widen case-list scope either.
    forged_reader = _forged(s.reader)
    with pytest.raises(PermissionError):
        s.cases.get_case_by_id(s.case_a.id, actor=forged_reader)
    assert [c.id for c in s.cases.list_cases(forged_reader)] == []
    assert [c.id for c in s.auth.get_user_cases(forged_reader)] == []
    assert s.case_a.id in [c.id for c in s.cases.list_cases(s.owner)]
    assert s.case_b.id not in [c.id for c in s.cases.list_cases(s.owner)]


def test_user_management_requires_admin_actor(isolated_services):
    s = isolated_services
    before_hash = s.session.get(User, s.reader.id).password_hash
    denied = (None, s.owner, s.outsider, s.reader, s.inactive, _forged(s.reader))

    for actor in denied:
        with pytest.raises(PermissionError):
            s.auth.create_user(
                "bypass", "bypass@synthetic.test", "password", "Bypass",
                UserRole.INVESTIGATOR, actor=actor,
            )
        with pytest.raises(PermissionError):
            s.auth.update_user(s.reader.id, full_name="Bypass", actor=actor)
        with pytest.raises(PermissionError):
            s.auth.admin_reset_password(s.reader.id, "new-password", actor=actor)
        assert s.auth.get_user_by_username("bypass") is None

    s.session.expire_all()
    assert s.session.get(User, s.reader.id).full_name == "Reader"
    assert s.session.get(User, s.reader.id).password_hash == before_hash

    created = s.auth.create_user(
        "allowed", "allowed@synthetic.test", "password", "Allowed",
        UserRole.INVESTIGATOR, actor=s.admin,
    )
    assert created.role == UserRole.INVESTIGATOR
    assert s.auth.get_user_by_username("allowed").id == created.id
    assert s.auth.count_active_admins(actor=s.admin) == 2
    with pytest.raises(PermissionError):
        s.auth.count_active_admins(actor=s.reader)


def test_first_run_admin_is_the_only_actorless_creation_path():
    load_all_models()
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            auth = AuthService(session)
            with pytest.raises(PermissionError):
                auth.create_user(
                    "reader", "reader@synthetic.test", "password", "Reader",
                    UserRole.READ_ONLY,
                )
            bootstrap = auth.create_user(
                "admin", "admin@synthetic.test", "password", "Admin", UserRole.ADMIN,
            )
            assert bootstrap.role == UserRole.ADMIN
            with pytest.raises(PermissionError):
                auth.create_user(
                    "admin2", "admin2@synthetic.test", "password", "Admin 2", UserRole.ADMIN,
                )
            assert auth.count_active_admins() == 1
    finally:
        engine.dispose()


def test_last_admin_self_demotion_and_self_deactivation_are_denied(isolated_services):
    s = isolated_services
    auth = s.auth

    # A different administrator may be demoted while two admins still exist.
    assert auth.update_user(
        s.second_admin.id, role=UserRole.INVESTIGATOR, actor=s.admin
    ).role == UserRole.INVESTIGATOR
    assert auth.count_active_admins() == 1

    # The last active administrator can neither lose the role nor be
    # deactivated, even when they are the caller.
    with pytest.raises(PermissionError, match="own administrator role"):
        auth.update_user(s.admin.id, role=UserRole.INVESTIGATOR, actor=s.admin)
    with pytest.raises(PermissionError, match="own account"):
        auth.update_user(s.admin.id, is_active=False, actor=s.admin)
    s.session.expire_all()
    assert s.session.get(User, s.admin.id).role == UserRole.ADMIN
    assert s.session.get(User, s.admin.id).is_active is True

    # Non-security profile edits by the actor on themselves still work.
    assert auth.update_user(s.admin.id, full_name="Renamed", actor=s.admin).full_name == "Renamed"
    assert auth.update_user(
        s.second_admin.id, role=UserRole.ADMIN, actor=s.admin
    ).role == UserRole.ADMIN
    assert auth.count_active_admins() == 2


def test_reset_password_actor_is_persisted_and_effective(isolated_services):
    s = isolated_services
    assert s.auth.admin_reset_password(
        s.reader.id, "new-password", actor=s.admin
    )
    s.session.expire_all()
    stored = s.session.get(User, s.reader.id)
    assert verify_password("new-password", stored.password_hash)
