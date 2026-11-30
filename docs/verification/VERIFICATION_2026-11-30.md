# IDFA controlled verification — 2026-11-30

Scope: owner decision D-2026-11-30-012 (scoped verification only). No test file
was created, modified or deleted. No original database, evidence, stash or
branch was changed. No external AI/API probe, model/map download, installer
build or CI was performed.

## Environment
- OS: Windows; CPU: Intel i7-7700HQ, 8 logical cores; RAM: 15.9 GB total / 6.8 GB free; D: 87.2 GB free.
- Python: 3.12.10. Isolated venv: `D:\IDFA\idfa_verify_worktree\.venv_verify`
  (`.venv` junction for launcher tests).
- Installed from `requirements.txt` + `pytest`: PySide6 6.12.0 / pyside6-pdf,
  SQLAlchemy 2.1.9, Alembic 1.20.1, FastAPI 0.165.0, httpx 0.29.0, pytsk3
  20260715, libewf-python 20260924, pytest 9.2.0, reportlab, PyYAML, psutil,
  python-jose, passlib, uvicorn, Pillow.
- Unavailable/not exercised: Ollama, Qdrant, Tesseract, python-registry,
  python-evtx, mutagen, geoip2 + licensed GeoIP DB, offline map assets, large
  models, external AI providers.
- Isolation: `IDFA_CONFIG_DIR=D:\IDFA\idfa_verify_data\config`,
  `APP__DATA_DIR=D:\IDFA\idfa_verify_data\data`, separate backup/data/logs,
  `QT_QPA_PLATFORM=offscreen` for automated GUI tests.

## Database safety and migration verification
- Production DB `D:\IDFA\idfa.db` (6,250,496 bytes, SHA-256
  `17ca9eaed0ce9059beb8ddd555361a2c95eb665439586db2c7937b8a30bd29a5`) was
  copied with `sqlite3.Connection.backup`, never modified. Backup SHA-256
  `1b2a572fd7653aced3e6412da7e30f633b18ce287ad32082a8a2b5290b859081`.
- Backup pre-state: `integrity_check=ok`, `foreign_key_check=[]`,
  `alembic_version=009`, 27 tables.
- Two published-migration defects were confirmed on the disposable copy and
  corrected in source:
  - 018 used `op.create_unique_constraint` on SQLite (unsupported ALTER) → now
    declares the unique key inside `CREATE TABLE`.
  - 019 used the obsolete four-argument `batch_op.create_index` → now uses the
    two-argument batch signature.
- After correction: `alembic upgrade head` from 009 → 027 exit 0; fresh DB
  upgrade → 027 exit 0. Both DBs report `integrity_check=ok`,
  `foreign_key_check=[]`; upgraded DB has 40 tables.
- Schema inspection confirmed: support FKs `ON DELETE CASCADE`, two unique
  constraints, single-source CHECK, three support indexes; observation
  content-key/status columns and indexes; consent table with 12 columns and
  four named indexes matching the model.

## Test execution
- Collection: `pytest --collect-only -q` → **1097 tests collected**, exit 0
  (after copying synthetic fixtures into the isolated workspace only).
- Full-suite attempt: bounded at 1800 s, reached ~72%, timed out with
  SIGTERM (exit 143). Partial log retained in the isolated verification data.
  It was not used as a pass/fail gate.
- Targeted tiers (sequentially, no xdist):
  - Pipeline tier: 156 passed, 6 failed → corrected production defects in
    bulk-intake signal contract and email/mbox attachment content default.
  - AI/retrieval tier: 33 failed → 13 → 6 after corrections; remaining 6 are
    stale fixtures (missing lease/consent tables, outdated worker route list).
  - Investigation/GUI tier: 19 failed, 15 errors → corrected graph ID
    iteration, Qt graticule API, navigation icon, Ollama shutdown hook,
    authoritative-support fallback display; consolidated rerun below is green.
  - Launcher tier: 6 passed, 1 failed (`test_real_worker_is_reused...` timed
    out after 120 s waiting for absent Qdrant/Ollama services) — environmental.
- Final consolidated rerun of all affected production areas:
  `170 passed, 1 warning in 171.54s`, exit 0. Warning is a Qt deprecation in
  `case_management_page.py`, not a failure.

## Defects corrected during verification
- Migrations 018 and 019 SQLite compatibility (see above).
- Consent service boundary: `revoke_consent`, `revoke_purpose` and
  `list_consents` now reload the actor, require active status and case write
  access; UI callers updated.
- Embedding consent recheck uses a fresh thread-owned SQLAlchemy session and
  is performed inside the lease immediately before transmission.
- Provider budget: canonical DB path, `cloud`/`default` key convergence,
  awaited cancellation and lease-loss race (Worker 05).
- Worker `/generate` preserves HTTP 403/503 instead of converting them to a
  200 response; consent is checked before leasing and rechecked in-lease.
- Relationship graph: `AnalysisService._build_relationships` iterates scalar
  PKs correctly; graticule uses supported `QGraphicsScene.addLine` signature;
  support detail shows legacy references and evidence IDs; navigation icon
  and Ollama shutdown hook added; investigation-tools observation review and
  correction reconsideration wired.
- Evidence/extraction: EWF `.EAA` validation derives the real `.E01` sibling;
  split-raw gap detection uses a literal stem match; attachment content is
  metadata-only by default.

## Blocked / not run (not claimed as verified)
- `tests/test_worker_cloud_consent_isolated.py` (4 tests) and
  `tests/test_evidence_export_safety.py::test_export_creates_new_segmented_copy`
  use fixtures that predate migration 020/027 and the service-layer actor
  guard. Fixing them requires separately authorized test-file changes.
- `tests/test_worker_auth_isolated.py::test_health_is_the_only_public_route`
  hard-codes 11 sensitive routes; the production worker now has additional
  authenticated routes (`/analysis/cloud-passage`, `/generate/case-chat`,
  `/worker-identity/{nonce}`). Test fixture update required.
- Real launcher reuse test needs local Qdrant/Ollama services; not installed or
  started (no download authorization).
- Native Windows visual/DPI/accessibility acceptance and full GUI-driven
  synthetic investigation remain owner-required with a real desktop session.
- P04-03 retrieval benchmark and P05-03 AI accuracy evaluation remain
  verification-gated; mocked/local-only checks are not model-accuracy evidence.

## Bounded full-suite manifest (second pass)
The 1800-second single run was replaced by 11 bounded file groups.
- Collected files: 208; collected tests: **1097**.
- JUnit manifest: `idfa_verify_data/logs/test_manifest.csv`
- Results: **1071 PASS, 22 FAIL, 4 SKIP** (no ERROR).
- Group exits: 9, 10, 11 → 0; groups 1–8 → non-zero (failures); group 1 also
  exited with a Windows process-abort code after writing its JUnit XML.
- Skips: two symlink-permission cases, one EWF-fixture case, one report symlink case.
- Failures were diagnosed: 11 were already fixed in later source edits, 9 are
  stale test fixtures/expectations requiring separately authorized test changes,
  one is a missing local service fixture, and one is a launcher timeout with
  absent Qdrant/Ollama. No security assertion was weakened.

## Local retrieval evaluation (P04-03)
- Real Ollama `all-minilm:latest` + isolated Qdrant on `127.0.0.1:6333`.
- Default production chunking 1200/200: hybrid R@20 **28/30**, MRR **0.8153**,
  semantic 25/30, keyword 12/30; FTS syntax errors 0; cross-case leakage 0;
  median latency keyword 1.79 ms / semantic 623.41 ms / hybrid 622.57 ms.
- Labelled 6000/200 comparison: hybrid 30/30, MRR 0.8200, semantic 29/30.
- Corrected a real defect: `SearchService.client` reused an httpx AsyncClient
  across separate event loops; it is now recreated when the loop changes.
- Record: `docs/verification/P04-03.md`.

## AI accuracy evaluation (P05-03) — not completed
`eval_kit/run_eval.py --mode full --llm` was launched against the real worker
path (`--worker-url http://127.0.0.1:18001`) with the token header wired into the
verification copy and local `phi3:mini`/`all-minilm`. The run did not finish
within the available time bound and was terminated (exit -1). No accuracy claim
is made. P05-03 remains BLOCKED / AWAITING_OWNER_AUTHORIZATION; a resumed run
must use a longer bounded window and independent claim labelling before scoring.

## Conclusion
Source implementation is unchanged in scope; verification found and corrected
real production defects. Automated regression over all affected areas passes
(170 tests), and the bounded full-suite manifest accounts for all 1097 collected
tests. Remaining failures are stale test fixtures or absent external services,
not unresolved production defects identified in this run. Retrieval evaluation
is recorded; AI accuracy, performance, native GUI and final security review
remain in progress or owner-dependent.
