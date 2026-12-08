"""Deleted File Recovery must scan every partition and keep what it finds."""
from __future__ import annotations

import asyncio

import httpx
from sqlalchemy import select

import worker.main as worker
from app.artifacts.models import Artifact
from app.auth.models import User, UserRole
from app.examination.models import ExaminationOperation, JobStatus
from app.examination.service import ExaminationService
from tests.test_artifact_records import records, session  # noqa: F401


def test_every_mountable_partition_is_scanned(monkeypatch, tmp_path):
    image = tmp_path / "evidence.img"
    image.touch()
    monkeypatch.setattr(
        worker, "get_partitions", lambda _: [{"offset": 100}, {"offset": 200}, {"offset": 300}]
    )

    def mount(_, offset):
        # The last partition cannot be mounted: earlier findings must survive.
        monkeypatch.setattr(worker, "_fs_info", None if offset == 300 else object())
        return {"error": "unsupported"} if offset == 300 else {"fs_type": "test"}

    monkeypatch.setattr(worker, "get_filesystem_info", mount)
    monkeypatch.setattr(worker, "walk_and_extract_artifacts", lambda _img, offset, **kw: [
        {"name": f"gone-{offset}", "deleted": True},
        {"name": f"live-{offset}", "deleted": False},
    ])

    response = worker._examine_sync(worker.ExamineRequest(
        case_id=1, evidence_id=1, image_path=str(image), operation="deleted_recovery",
    ))

    assert response.success, response.error
    found = [r for r in response.results if r["type"] == "deleted_files"]
    assert [r["data"]["partition_offset"] for r in found] == [100, 200]
    assert [[f["name"] for f in r["data"]["files"]] for r in found] == [["gone-100"], ["gone-200"]]
    assert [r["data"]["partition_offset"] for r in response.results
            if r["type"] == "partition_warning"] == [300]


def test_recovered_entries_are_saved_as_deleted_artifacts(session, records):  # noqa: F811
    case, evidence = records
    admin = session.get(User, case.created_by_id)
    admin.role = UserRole.ADMIN
    session.commit()
    result = {"success": True, "results": [{
        "type": "deleted_files",
        "data": {"partition_offset": 2048, "files": [
            {"name": "gone.txt", "path": "/gone.txt", "inode": 9, "deleted": True},
        ]},
        "summary": "Recovered 1 deleted files",
        "artifact_count": 1,
    }]}

    def handle(request):
        return httpx.Response(200, json=result if request.url.path == "/examine" else {})

    async def run():
        service = ExaminationService(session)
        service._client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        job = service.create_job(
            case.id, evidence.id, ExaminationOperation.DELETED_RECOVERY, created_by=admin
        )
        session.commit()
        try:
            assert await asyncio.wait_for(service.start_job(job.id), 20)
        finally:
            await service.close()
        return job

    job = asyncio.run(run())

    assert job.status == JobStatus.COMPLETED
    stored = session.execute(select(Artifact)).scalars().all()
    assert [(a.name, a.description) for a in stored] == [("gone.txt", "Deleted file")]
