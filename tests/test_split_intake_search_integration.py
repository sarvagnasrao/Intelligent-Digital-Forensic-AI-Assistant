"""Synthetic split RAW intake through native examination and FTS search."""
import asyncio
import hashlib
from pathlib import Path
from types import SimpleNamespace

import httpx
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from test_real_image_rehearsal import make_image


def test_managed_split_raw_intake_to_search(tmp_path, config_home):
    import worker.main as worker
    from app.artifacts.models import Artifact
    from app.artifacts.service import SearchService
    from app.auth.models import Case, User
    from app.config import Config, save_config, set_data_dir
    from app.db import Base, load_all_models
    from app.db.session import _FTS_TABLE_SQL, _FTS_TRIGGER_SQL
    from app.evidence.models import Evidence, HashAlgorithm
    from app.evidence.service import EvidenceService
    from app.examination.models import ExaminationJob, ExaminationOperation, JobStatus
    from app.examination.service import ExaminationService

    data = tmp_path / "data"
    data.mkdir()
    save_config(set_data_dir(Config(), data))
    original = tmp_path / "source.img"
    make_image(original)
    raw = original.read_bytes()
    first, second = tmp_path / "source.001", tmp_path / "source.002"
    first.write_bytes(raw[:700000])
    second.write_bytes(raw[700000:])
    expected = hashlib.sha256(raw).hexdigest()

    load_all_models()
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'case.db').as_posix()}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text(_FTS_TABLE_SQL))
        for statement in _FTS_TRIGGER_SQL:
            connection.execute(text(statement))
    try:
        with Session(engine, expire_on_commit=False) as session:
            user = User(username="split", email="split@example.test",
                        password_hash="x", full_name="Synthetic examiner")
            session.add(user)
            session.flush()
            case = Case(case_id="CASE-SPLIT", title="Synthetic split", created_by_id=user.id)
            session.add(case)
            session.commit()
            result = EvidenceService(session).bulk_register(
                case.id, [str(second), str(first)], registered_by=user, copy_to_store=True
            )
            assert result["registered_count"] == 1, result
            assert result["failed_count"] == 0, result
            evidence = session.get(Evidence, result["registered"][0]["evidence_pk"])
            assert any(
                entry.algorithm == HashAlgorithm.SHA256
                and entry.is_reference and entry.hash_value == expected
                for entry in evidence.hashes
            )
            stored = EvidenceService._split_image_parts(Path(evidence.stored_path))
            assert len(stored) == 2
            assert hashlib.sha256(b"".join(p.read_bytes() for p in stored)).hexdigest() == expected
            assert hashlib.sha256(first.read_bytes() + second.read_bytes()).hexdigest() == expected
            exam = ExaminationJob(
                job_id="EX-SPLIT", case_id=case.id, evidence_id=evidence.id,
                operation=ExaminationOperation.FILE_TRAVERSAL,
                status=JobStatus.PENDING, created_by_id=user.id,
            )
            session.add(exam)
            session.commit()

            async def examine():
                service = ExaminationService(session)
                service._client = httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=worker.app),
                    base_url="http://isolated-worker",
                )
                try:
                    return await asyncio.wait_for(service.start_job(exam.id), 30)
                finally:
                    await service.close()

            assert asyncio.run(examine()), exam.error_message
            assert exam.status == JobStatus.COMPLETED
            matches = asyncio.run(SearchService(session).keyword_search(
                case.id, '"courier@relay.test"'
            ))
            assert {row["artifact"].name.lower() for row in matches} == {"message.txt", "receipt.txt"}
            for row in matches:
                artifact = row["artifact"]
                assert isinstance(artifact, Artifact)
                assert artifact.case_id == case.id
                assert artifact.evidence_id == evidence.id
                assert artifact.examination_job_id == exam.id
                assert artifact.source_path
    finally:
        engine.dispose()


def test_later_ewf_segment_opens_complete_ordered_set(tmp_path, monkeypatch):
    """Contract test only: fake pyewf does not validate native EWF decoding."""
    import worker.main as worker

    first = tmp_path / "image.E01"
    second = tmp_path / "image.E02"
    first.write_bytes(b"synthetic first segment")
    second.write_bytes(b"synthetic second segment")
    opened = []

    class Handle:
        def open(self, filenames):
            opened.extend(filenames)

        def close(self):
            pass

    monkeypatch.setattr(worker, "PYEWF_AVAILABLE", True)
    monkeypatch.setattr(worker, "pyewf", SimpleNamespace(handle=Handle), raising=False)
    monkeypatch.setattr(worker, "EWFImgInfo", lambda handle: handle)
    worker._create_img_info(str(second))
    assert opened == [str(first), str(second)]
