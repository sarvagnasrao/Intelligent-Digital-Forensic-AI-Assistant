"""Choosing a filter on the Files page applies it without pressing Search."""
from app.ui.base import CaseContext
from app.ui.pages.artifacts_search_page import ArtifactsSearchPage


class _Inventory:
    def __init__(self):
        self.calls = []

    def list_case_evidence(self, case_id):
        return []

    def list_case_artifacts(self, *args, **kwargs):
        self.calls.append(args)
        return []


def test_each_filter_reloads_when_chosen(qt_app):
    service = _Inventory()
    page = ArtifactsSearchPage()
    page.set_search_service(service)
    page.set_case_context(CaseContext(1, "CASE-1", "Case", "open", "normal", "Tester"))

    for box in (page.type_filter, page.content_filter, page.evidence_filter):
        before = len(service.calls)
        box.activated.emit(0)  # what a user's choice sends; programmatic changes do not
        assert len(service.calls) == before + 1

    before = len(service.calls)
    page.regex_check.click()
    assert len(service.calls) == before + 1
    page.close()
