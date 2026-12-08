"""The Examine page must show an evidence status saved by another session."""
from __future__ import annotations


def test_refresh_shows_the_new_evidence_status(qt_app, config_home, data_dir):
    from app.auth.models import Case, User, UserRole
    from app.config import Config, save_config, set_data_dir
    from app.db import load_all_models
    from app.db.session import (
        close_db,
        get_session_factory,
        init_db,
        session_scope,
    )
    from app.evidence.models import Evidence, EvidenceStatus
    from app.evidence.service import EvidenceService
    from app.ui.base import CaseContext
    from app.ui.pages.examination_page import ExaminationPage

    save_config(set_data_dir(Config(), data_dir))
    load_all_models()
    close_db()
    init_db()
    session = get_session_factory()()
    try:
        user = User(username="admin", email="a@test", password_hash="x",
                    full_name="Admin", role=UserRole.ADMIN)
        session.add(user)
        session.commit()
        case = Case(case_id="CASE-0001", title="t", priority="medium",
                    status="open", created_by_id=user.id)
        session.add(case)
        session.commit()
        item = Evidence(
            case_id=case.id, evidence_id="E001", name="disk",
            source_path="disk.img", status=EvidenceStatus.INTEGRITY_VERIFIED,
            registered_by_id=user.id,
        )
        session.add(item)
        session.commit()

        page = ExaminationPage(nav=None)
        page.set_evidence_service(EvidenceService(session))
        page.case_context = CaseContext(case.id, case.case_id, case.title,
                                        "open", "medium", "Admin")
        page._populate_evidence_combo()

        with session_scope() as other:
            other.get(Evidence, item.id).status = EvidenceStatus.EXAMINED
        page._populate_evidence_combo()

        row = [page.evidence_model.item(0, c).text()
               for c in range(page.evidence_model.columnCount())]
        assert "Examined" in row
    finally:
        session.close()
        close_db()
