"""Linking evidence must change something the investigator can see."""
from __future__ import annotations

from app.ui.device_dialog import DeviceDialog


class _NoDevices:
    def __init__(self, session):
        pass

    def list_devices(self, case_id):
        return []


def test_linked_evidence_is_listed_above_the_identifier_leads(qt_app, monkeypatch):
    monkeypatch.setattr("app.ui.device_dialog.DeviceService", _NoDevices)

    dialog = DeviceDialog(None, 1, None, [])

    column = dialog.links.parentWidget().layout()
    assert column.indexOf(dialog.links) < column.indexOf(dialog.candidates)
