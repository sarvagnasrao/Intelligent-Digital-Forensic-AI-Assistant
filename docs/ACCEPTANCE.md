# IDFA Acceptance Criteria

All runtime validation is deferred until the project owner explicitly authorizes
testing. `testing_authorized` is `false` in `PROJECT_STATE.yaml`.

## Final product acceptance (summary)

1. Reliable ingestion of disk images and standalone evidence with verified
   hashes and provenance.
2. Autonomous artifact extraction across the supported format matrix.
3. Immediate keyword search availability after examination.
4. Semantic + hybrid (RRF) retrieval with citations.
5. NER and entity resolution with source quotes.
6. Incremental knowledge graph construction.
7. Autonomous AI evidence understanding with unverified, cited outputs.
8. Timeline reconstruction and temporal correlation.
9. Persistent case-specific AI memory and progressive learning without
   retraining.
10. Proactive investigative lead discovery with literal excerpts.
11. Contradiction and anomaly detection.
12. Intelligent Q&A with citations and insufficient-evidence handling.
13. Direct DB answers for simple facts without LLM.
14. Interactive knowledge graph visualization.
15. Offline Geo Map.
16. Investigator review and findings management.
17. Evidence-linked reports.
18. Offline AI operation.
19. Optional, explicitly authorized cloud AI acceleration.
20. Persistent queues and crash recovery.
21. Secure, case-isolated evidence management.
22. Reliable Windows desktop deployment.

## Final-sprint acceptance position (2026-11-30)

Source inspection shows connected implementations for the 22 FRs and the
mandatory extensions except where an external dependency or owner decision is
required (see `PROJECT_STATE.yaml`). This is **implementation evidence only**.
No acceptance criterion is promoted to verified: task statuses are 16 DONE
(historical evidence), 32 REVIEW (source-implemented, verification
unauthorized) and 7 BLOCKED (benchmarks, native visual acceptance, clean-install
acceptance and GUI demonstration). `testing_authorized` remains `false`.

## Deferred validation activities

- Full pytest suite (last recorded: 1089 passed, 3 skipped at f7252e8).
- Native Windows visual/DPI acceptance (P10-03).
- EWF + FAT16/NTFS/exFAT/ext fixture coverage (P02-03).
- Live NVIDIA/cloud evidence runtime behavior (never tested by owner instruction).
- Clean install/upgrade/uninstall acceptance (P11-03).
- GUI-driven synthetic investigation (P12-01).

No tests were created, modified, or executed in Phase 00.
