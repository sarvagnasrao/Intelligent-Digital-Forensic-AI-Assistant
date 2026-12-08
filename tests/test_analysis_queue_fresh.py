"""The queue shows what the runner saved, not the copy the page loaded earlier."""
from sqlalchemy.orm import sessionmaker

from app.analysis.models import AnalysisJob, AnalysisJobStatus
from tests.test_analysis import data, service, session  # noqa: F401  (shared fixtures)


def test_list_jobs_rereads_a_status_saved_by_another_session(session, service, data):  # noqa: F811
    case_id = data[0].id
    service.enqueue_missing(case_id, created_by=data[1])
    session.commit()
    shown = service.list_jobs(case_id)  # the page keeps these objects alive
    assert shown[0].status == AnalysisJobStatus.PENDING

    with sessionmaker(bind=session.bind)() as runner_session:
        runner_session.get(AnalysisJob, shown[0].id).status = AnalysisJobStatus.COMPLETED
        runner_session.commit()

    assert service.list_jobs(case_id)[0].status == AnalysisJobStatus.COMPLETED
