# Phase 00 Closeout

## Data directory ambiguity (pending owner decision)
- GUI Settings reported data dir `D:\IDFA`; worker was realigned to `D:\IDFA`.
- Open case chat history resides in `E:\IDFA_Data`. `E:\IDFA_Data` is the
  historical data root referenced by legacy path mappings.
- Resolution precedence: `%APPDATA%\IDFA\config.yaml` -> `app.data_dir`; env
  override `APP__DATA_DIR`; launcher reads the same config. No automatic merge
  or migration is performed.
- No database was moved, merged, deleted or modified in Phase 00. Owner must
  state which root is authoritative before any data operation.

## Git publication strategy (safe)
- Current branch `integration/idfa-desktop-20261128`, HEAD `d5f9e53...`.
- Outgoing commit `2fb0f48` contains three split disk images
  (`forensic_case_kit/evidence/DISK-03_SplitRaw/AURORA-SPLIT.001/.002/.003`).
  Deleting them in a new commit would still publish the blobs via prior history.
- Strategy: create a separate clean publication branch by reconstructing history
  without the three images (e.g. `git filter-repo`/`git filter-branch` on a
  copy, or cherry-pick non-image commits onto a fresh branch). Preserve the
  existing branch and local files. Do not force-push.
- Credential/evidence scan of 38 outgoing commits / 227 blobs found no strong
  key formats; only the three split images flagged.
- CI (`portable-quality.yml`) triggers on push only to `improvement/gui-polish`
  and `improvement/forensic-hardening-roadmap`, and on pull requests. Pushing
  `integration/idfa-desktop-20261128` alone would not trigger tests.

## Roadmap reconciliation (owner Phase 00–10 vs existing Phase 00–12)
| Owner phase | Existing task IDs | Notes |
|---|---|---|
| 00 Consolidation | P00-00..P00-04 (DONE), P00-05 (docs) | This closeout |
| 01 Forensic foundation | P01-01..P01-08 (DONE) | Worker auth, consent, integrity |
| 02 High-performance ingestion | P02-01..P02-05 | P02-03 REVIEW (fixtures) |
| 03 Unified AI engine | P03-01..P03-05, P04-01..P04-03, P05-01..P05-03 | reorganized; IDs preserved |
| 04 Autonomous evidence understanding | P06-01..P06-03 | entities/graph/timeline |
| 05 Persistent case memory & learning | P06-01, P08-01, case_memory | new case notes |
| 06 Intelligent investigation engine | P05-01..P05-03, P07-04, P07-06 | RAG, leads |
| 07 Advanced capabilities | P07-01..P07-05 | anomaly/creds/watchlists/contradiction/geo |
| 08 Investigator interface | P08-01..P08-05, P10-01..P10-03 | |
| 09 Optimization & acceptance | P09-01..P09-03, P12-01..P12-02 | |
| 10 Final release | P11-01..P11-03, P12-03 | |

No task IDs were removed; historical verification records preserved.

## Blockers (explicit)
1. Data folder authority unresolved.
2. Git publication blocked by split images in history.
3. Cloud runtime unverified.
4. EWF/filesystem fixture coverage incomplete.
5. Native Windows visual/DPI acceptance unverified.
6. testing_authorized = false.
