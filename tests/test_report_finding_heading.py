"""A report must name each finding and say truthfully who rejected it."""
from datetime import UTC, datetime
from enum import Enum
from types import SimpleNamespace as NS

from reportlab.platypus import Paragraph

from app.reports.generator import ReportGenerator


class Value(Enum):
    REJECTED = "rejected"
    VERIFIED = "verified"
    INVESTIGATOR = "investigator"


def _text(status) -> str:
    finding = NS(finding_id="F002", title="Staging <attempt>", status=status,
                 origin=Value.INVESTIGATOR, created_by=None, created_at=None,
                 verified_at=datetime(2026, 1, 2, tzinfo=UTC), verified_by=NS(full_name="Reviewer"),
                 description="Description", conclusion=None, artifact_links=[])
    return "\n".join(p.getPlainText() for p in ReportGenerator()._render_finding(finding)
                     if isinstance(p, Paragraph))


def test_finding_heading_carries_the_title():
    assert "F002: Staging <attempt>" in _text(Value.VERIFIED)


def test_rejected_finding_is_not_reported_as_verified_by_anyone():
    text = _text(Value.REJECTED)
    assert "Rejected by: Reviewer" in text
    assert "Verified by" not in text
    assert "Verified by: Reviewer" in _text(Value.VERIFIED)
