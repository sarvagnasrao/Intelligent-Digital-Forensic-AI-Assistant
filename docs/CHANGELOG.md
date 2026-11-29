# IDFA Changelog

## Unreleased (Phase 00 consolidation)

- Added `docs/ARCHITECTURE.md`, `docs/REQUIREMENTS.md`, `docs/TASKS.md`,
  `docs/ACCEPTANCE.md`, `docs/CHANGELOG.md`.
- Updated `PROJECT_STATE.yaml` (testing_authorized=false, current_phase=00).
- Appended Phase 00 consolidation decision to `docs/DECISIONS.md`.

## 2026-11-28 (uncommitted working tree)

- Cross-source autonomous lead review: `app/analysis/cloud_leads.py`,
  `task="correlation"` in cloud client/worker, `Lead:` handling and
  `_save_investigation_lead` in AI analysis page, runner scheduling,
  throttling in cloud queue.
- Case-scoped follow-up memory and worker prompt hint.
- Local case notes (`Remember:`/recall) via `app/ai/case_memory.py`.
- Context allocation fix in `worker/main.py::prepare_evidence`.
- Case privacy / destination-scoped cloud consent (migration 009).
- Embeddings `disabled` provider; named cloud chat route `/generate/case-chat`.

## 2026-11-28 (committed)

- `d5f9e53` Add consent-scoped cloud analysis of extracted evidence (29 files).
- `456bae9` checkpoint: preserve local desktop integration work.
- `5a8fa59` docs: add synthetic investigation walkthrough fixture.
- `50a1ef4` docs: record green frozen-tree gate and close eligible tasks.
- `f7252e8` docs: record P10-01 integration and frozen-tree gate requirement.
- `c676c36` P10-01 repair artifact deletion, diagnostics thread lifecycle.
- `2fb0f48` integrate: close review defects and validate image reader matrix.
- `f2614ce` test(P02-03): validate image readers and filesystem matrix.
