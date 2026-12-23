"""Load the synthetic "Kestrel Freight" demo case into the configured IDFA database.

The case is wholly fictional: an insider-leak story told by two split raw
images (``.001/.002/.003``) in ``tests/demo_case/kestrel_case/evidence/``.
This importer drives the same services the GUI uses, so what you see afterwards
is exactly what an investigator would have produced by hand:

1. check the bundled segments against ``image_manifest.json``
2. create the case, register both images with their acquisition SHA-256
3. verify integrity (SHA-256 + MD5)
4. run a Deep examination of each image and the no-model background analysis
5. record finding F001 with its source files and mark it verified
6. optionally (``--index``) build the semantic index, which needs Ollama

It never touches an existing case: if the case id exists it stops. Run it with
the local worker up (``START_IDFA.bat -NoGui`` is enough) and the GUI closed or
sitting on another case::

    .venv\\Scripts\\python.exe scripts\\prepare_kestrel_demo.py --create --username admin
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "tests" / "demo_case" / "kestrel_case"
EVIDENCE_DIR = CASE_DIR / "evidence"
MANIFEST = EVIDENCE_DIR / "image_manifest.json"

DEFAULT_CASE_ID = "KFS-2026-014"
TITLE = "Kestrel Freight - suspected pricing data leak (SYNTHETIC, not real evidence)"
SUMMARY = (
    "Fictional training case. Pricing analyst Rohan Verma is suspected of copying the "
    "confidential Q4 rate card to a USB stick and a file-drop site on 14 Oct 2026 before "
    "joining competitor SwiftHaul. All names, numbers and events are invented; e-mail "
    "domains are reserved example.test and IPs are TEST-NET."
)
OBJECTIVE = (
    "Establish what happened to Q4_Pricing_Master.xlsx on 14 Oct 2026: who copied it, to "
    "where, and what was deleted afterwards."
)

# (label, folder, image stem, evidence name, description)
IMAGES = (
    ("laptop", "Laptop", "KF-LT-0231", "Laptop KF-LT-0231 (Kestrel-issued)",
     "Synthetic FAT32 laptop disk image, three raw segments."),
    ("phone", "Phone", "RV-PHONE", "Phone RV-PHONE (personal)",
     "Synthetic FAT32 phone storage image, three raw segments."),
)

FINDING_TITLE = "Confidential Q4 pricing workbook copied and the copy deleted on 14 Oct 2026"
FINDING_DESCRIPTION = (
    "On 14 Oct 2026 the laptop's USB log shows a removable drive connected at 22:41 and the "
    "file-access audit log records Q4_Pricing_Master.xlsx being copied to drive E: at 22:45. "
    "A second copy, Q4_Pricing_Master_COPY.xlsx, was created at 22:47 and deleted at 23:08; "
    "its directory entry survives (content not recoverable). Uploads to filedrop.example.test "
    "(203.0.113.45) with code kf-q4-4411 follow at 22:50 and 22:58."
)
FINDING_CONCLUSION = (
    "The workbook was copied to removable media and uploaded off-network the same evening, "
    "and the local copy was removed afterwards. Intent and authorship still need corroboration "
    "from the phone and from the account logs."
)
# Source files for F001 (name -> relevance); both exist in the laptop image.
FINDING_SOURCES = (
    ("Q4_Pricing_Master_COPY.xlsx", "supports"),
    ("file_access_audit.log", "supports"),
)


def sha256_parts(parts: list[Path]) -> str:
    digest = hashlib.sha256()
    for part in parts:
        with part.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def segments(folder: str, stem: str, manifest: dict) -> list[Path]:
    names = sorted(manifest[stem]["segments"])
    return [EVIDENCE_DIR / folder / name for name in names]


def check_images(manifest: dict) -> dict[str, str]:
    """Return image stem -> full-image SHA-256, or raise if a segment is damaged."""
    hashes: dict[str, str] = {}
    for _label, folder, stem, _name, _desc in IMAGES:
        parts = segments(folder, stem, manifest)
        missing = [p.name for p in parts if not p.is_file()]
        if missing:
            raise FileNotFoundError(f"{stem}: missing segment(s) {', '.join(missing)}")
        actual = sha256_parts(parts)
        if actual != manifest[stem]["sha256_full_image"]:
            raise ValueError(
                f"{stem}: segments do not match image_manifest.json. If git changed line "
                "endings, re-clone; or rebuild with tests/demo_case/kestrel_case/build_case.py."
            )
        hashes[stem] = actual
    return hashes


def validate_worker(url: str) -> None:
    parsed = urlsplit(url)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in {"", "/"}):
        raise ValueError("Worker must be literal loopback HTTP with no credentials/path")


async def prepare(username: str, case_id: str, password: str, *, index: bool) -> None:
    sys.path.insert(0, str(ROOT))
    import httpx

    from app.analysis.service import AnalysisService
    from app.artifacts.models import Artifact
    from app.artifacts.service import SearchService
    from app.audit.service import AuditService
    from app.auth.service import AuthService
    from app.cases.service import CaseService
    from app.config import get_config
    from app.db import load_all_models
    from app.db.session import get_session_factory
    from app.evidence.models import HashAlgorithm
    from app.evidence.service import EvidenceService
    from app.examination.models import ExaminationOperation, JobStatus
    from app.examination.profiles import profile_parameters
    from app.examination.service import ExaminationService
    from app.findings.models import FindingStatus
    from app.findings.service import FindingService
    from sqlalchemy import select

    manifest = load_manifest()
    image_hashes = check_images(manifest)
    print("Bundled images match image_manifest.json.")

    config = get_config()
    validate_worker(config.worker.url)
    if not config.analysis.enabled:
        raise ValueError("Analysis must be enabled; no configuration will be changed")

    # The preparation never calls a model: an accidental LLM branch fails closed.
    async def reject_model(*args, **kwargs):
        raise RuntimeError("Model calls are forbidden by the Kestrel preparation script")

    AnalysisService._extract_with_llm = reject_model
    load_all_models()

    with get_session_factory()() as session:
        user = AuthService(session).authenticate_user(username, password)
        if user is None or not user.is_active:
            raise PermissionError("An existing active IDFA user is required")
        cases = CaseService(session)
        if cases.get_case_by_case_id(case_id) is not None:
            raise ValueError(
                f"{case_id} already exists; refusing to alter or replace it. "
                "Open it in IDFA, or pass --case-id for a second copy."
            )

        async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
            response = await client.get(config.worker.url.rstrip("/") + "/openapi.json", timeout=10)
            response.raise_for_status()
            if "/examine" not in response.json().get("paths", {}):
                raise ValueError("Expected local examination worker not found")

        case = cases.create_case(case_id, TITLE, SUMMARY, OBJECTIVE, "high", user)
        print(f"Created case {case_id} (database id {case.id}).")

        evidence_service = EvidenceService(session)
        evidence_rows = {}
        for label, folder, stem, name, description in IMAGES:
            first = segments(folder, stem, manifest)[0]
            evidence = evidence_service.register_evidence(
                case.id, name, str(first), description=description, registered_by=user,
                copy_to_store=False,
                reference_hashes={
                    HashAlgorithm.SHA256: image_hashes[stem],
                    HashAlgorithm.MD5: manifest[stem]["md5_full_image"],
                },
            )
            result = evidence_service.verify_integrity(evidence.id, user)
            ok = all(result.values())
            print(f"  {label}: {evidence.evidence_id} registered, integrity "
                  f"{'PASS' if ok else 'FAIL'} ({', '.join(a.value for a in result)})")
            if not ok:
                raise RuntimeError(f"{stem} failed integrity verification")
            evidence_rows[label] = evidence
        session.commit()

        examination = ExaminationService(session)
        examination._client = httpx.AsyncClient(trust_env=False, follow_redirects=False)
        analysis = AnalysisService(session)
        try:
            for label, evidence in evidence_rows.items():
                exam = examination.create_job(
                    case.id, evidence.id, ExaminationOperation.FULL_EXAMINATION,
                    parameters=profile_parameters("deep"), created_by=user,
                )
                job = analysis.enqueue_for_examination(
                    case.id, evidence.id, exam.id, user, manual=True,
                    parameters={"llm_enabled": False, "profile": "deep",
                                "build_timeline": True, "build_relationships": True,
                                "max_entities_per_artifact": 80},
                )
                if job is None or json.loads(job.parameters_json)["llm_enabled"] is not False:
                    raise RuntimeError("Could not establish no-model analysis before dispatch")
                session.commit()
                print(f"  {label}: examining (Deep)...")
                if not await examination.start_job(exam.id) or exam.status != JobStatus.COMPLETED:
                    raise RuntimeError(f"Examination incomplete: {exam.error_message}")
                session.refresh(job)
                result = await analysis.run(job.id, user)
                if not result.get("ok"):
                    raise RuntimeError(f"Analysis incomplete for {label}: {result}")
                count = session.execute(
                    select(Artifact.id).where(Artifact.evidence_id == evidence.id)
                ).all()
                print(f"  {label}: {len(count)} artifacts, analysis complete.")
        finally:
            await examination.close()

        findings = FindingService(session)
        finding = findings.create_finding(case.id, FINDING_TITLE, FINDING_DESCRIPTION, user,
                                          conclusion=FINDING_CONCLUSION)
        for name, relevance in FINDING_SOURCES:
            artifact = session.execute(
                select(Artifact).where(Artifact.case_id == case.id, Artifact.name == name)
                .order_by(Artifact.id)
            ).scalars().first()
            if artifact is None:
                raise RuntimeError(f"Expected source file {name} was not found after examination")
            findings.link_artifact(finding.id, artifact.id, relevance=relevance, actor=user)
        findings.update_finding(finding.id, status=FindingStatus.UNDER_REVIEW, updated_by=user)
        findings.verify_finding(
            finding.id, user,
            notes="Source files re-read in the evidence viewer; timestamps match the audit log.",
        )
        # The Findings page writes these when an investigator does it by hand.
        for action, details in (
            ("create", {}), ("link_artifact", {"count": len(FINDING_SOURCES)}),
            ("review", {"status": finding.status.value, "self_review": True}),
        ):
            AuditService(session).log_event(
                event_type="finding", action=action, result="success", user=user,
                case_id=case.id, target_type="finding", target_id=finding.id,
                details={"finding_id": finding.finding_id, **details},
            )
        session.commit()
        print(f"  finding {finding.finding_id}: verified, 2 sources linked.")

        if index:
            print("Building the semantic index (needs Ollama + Qdrant)...")
            outcome = await SearchService(session).index_artifacts(case.id)
            print(f"  index: {outcome}")

    print(f"\nReady. Open case {case_id} in IDFA. Walk-through: "
          "tests/demo_case/kestrel_case/README.md")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--create", action="store_true",
                        help="permit creating the demo case in the configured database")
    parser.add_argument("--username", default="admin", help="existing IDFA user (default: admin)")
    parser.add_argument("--case-id", default=DEFAULT_CASE_ID,
                        help=f"case id to create (default: {DEFAULT_CASE_ID})")
    parser.add_argument("--index", action="store_true",
                        help="also build the semantic index (needs Ollama and Qdrant)")
    parser.add_argument("--check", action="store_true",
                        help="only verify the bundled image segments, then exit")
    args = parser.parse_args(argv)

    if args.check:
        check_images(load_manifest())
        print("OK: both split images match image_manifest.json.")
        return 0
    if not args.create:
        parser.print_help()
        return 0
    # The password is asked for interactively; IDFA_DEMO_PASSWORD exists only so the
    # automated check can run unattended against a throwaway profile.
    password = os.environ.get("IDFA_DEMO_PASSWORD") or getpass.getpass(
        f"Password for existing IDFA user {args.username}: ")
    try:
        asyncio.run(prepare(args.username, args.case_id, password, index=args.index))
    except (ValueError, PermissionError, FileNotFoundError, RuntimeError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
