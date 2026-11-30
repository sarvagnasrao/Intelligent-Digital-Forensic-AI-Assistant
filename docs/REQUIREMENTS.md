# IDFA Requirements

Status terminology: NOT STARTED / PARTIALLY IMPLEMENTED / IMPLEMENTED — AWAITING
VERIFICATION / BLOCKED / AWAITING DECISION / VERIFIED. No new VERIFIED statuses
are assigned in Phase 00.

## Functional requirements

| ID | Description | Priority | Status | Key implementation refs |
|---|---|---|---|---|
| FR-01 | User registration and authentication | P1 | Implemented — awaiting verification | app/auth/service.py |
| FR-02 | Role-based user management | P1 | Implemented — awaiting verification | app/auth/models.py, app/ui/pages/user_management_page.py |
| FR-03 | Investigation case management | P1 | Implemented — awaiting verification | app/cases/service.py |
| FR-04 | Multiple evidence file uploads | P1 | Implemented — awaiting verification | app/evidence/service.py |
| FR-05 | Evidence integrity verification | P0 | Implemented — awaiting verification | app/evidence/service.py, app/audit |
| FR-06 | Automated text and metadata extraction | P1 | Partially implemented | worker/main.py, app/examination |
| FR-07 | Evidence indexing and retrieval (FTS + semantic + RRF) | P1 | Implemented — awaiting verification | app/artifacts/service.py, app/ai/embeddings.py |
| FR-08 | Natural-language AI investigation | P1 | Partially implemented | worker/main.py /generate, app/ui/pages/ai_analysis_page.py |
| FR-09 | Evidence citations and query history | P1 | Implemented — awaiting verification | app/ai/models.py, app/ai/chat_service.py |
| FR-10 | Automated entity identification | P1 | Partially implemented | app/analysis/extractors.py, app/analysis/llm.py |
| FR-11 | Entity relationship visualization | P1 | Partially implemented | app/ui/pages/entities_timeline_page.py |
| FR-12 | Timeline reconstruction | P1 | Partially implemented | app/analysis, app/ui/pages/entities_timeline_page.py |
| FR-13 | Anomaly detection | P1 | Implemented — awaiting verification | app/analysis/anomaly_service.py |
| FR-14 | Credential discovery and review | P1 | Implemented — awaiting verification | app/analysis/credential_service.py |
| FR-15 | Keyword monitoring / watchlists | P1 | Implemented — awaiting verification | app/analysis/watchlist_service.py |
| FR-16 | Investigation notes | P1 | Partially implemented | app/ai/case_memory.py (new) |
| FR-17 | Contradiction detection | P1 | Partially implemented | app/analysis/relationships.py |
| FR-18 | Forensic report generation | P1 | Implemented — awaiting verification | app/reports |
| FR-19 | Audit trail management | P1 | Implemented — awaiting verification | app/audit |
| FR-20 | Hardware and storage monitoring | P2 | Partially implemented | app/util/services.py |
| FR-21 | Case import and export | P1 | Implemented — awaiting verification | app/cases/bundle_service.py |
| FR-22 | Background evidence processing | P1 | Partially implemented | app/analysis/runner.py, app/analysis/service.py |
| FR-23 | Cloud AI acceleration (consent-scoped) | P1 | Implemented — awaiting verification | app/analysis/cloud_*.py, worker/cloud_analysis.py |
| FR-24 | Persistent processing queues and crash recovery | P1 | Partially implemented | app/analysis/service.py, examination jobs |
| FR-25 | Case-scoped cloud consent (destination hash) | P1 | Implemented — awaiting verification | app/auth/models.py (Case.cloud_evidence_scope) |
| FR-26 | Cross-source investigative lead discovery | P1 | Implemented — awaiting verification | app/analysis/cloud_leads.py |
| FR-27 | Persistent case memory (investigator notes) | P1 | Implemented — awaiting verification | app/ai/case_memory.py, app/ai/chat_service.py |
| FR-28 | Offline Geo Map | P1 | Implemented — awaiting verification | app/analysis/geo.py, app/ui/pages/entities_timeline_page.py |
| FR-29 | Interactive knowledge graph | P1 | Implemented — awaiting verification | app/analysis/relationships.py, app/ui/pages/entities_timeline_page.py |
| FR-30 | Direct factual answers without LLM | P2 | Implemented — awaiting verification | app/ai/direct_answers.py |

## Non-functional requirements

| ID | Description | Priority | Status |
|---|---|---|---|
| NFR-01 | Windows-only desktop deployment | P1 | Implemented — awaiting verification |
| NFR-02 | Local-first; no cloud without explicit consent | P0 | Implemented — awaiting verification |
| NFR-03 | No silent fallback to local inference when cloud selected | P0 | Implemented — awaiting verification |
| NFR-04 | Ollama-free operation when embeddings disabled | P1 | Implemented — awaiting verification |
| NFR-05 | Case isolation across all queries | P0 | Implemented — awaiting verification |
| NFR-06 | Worker localhost binding + HMAC auth + path authorization | P0 | Implemented — awaiting verification |
| NFR-07 | Credential protection via DPAPI | P0 | Implemented — awaiting verification |
| NFR-08 | Bounded, provider-paced cloud dispatch with cross-process reservations | P1 | Implemented — awaiting verification |
| NFR-09 | Persisted progress and resumable cloud analysis | P1 | Implemented — awaiting verification |
| NFR-10 | AI output marked unverified with literal excerpts | P0 | Implemented — awaiting verification |
| NFR-11 | No ownership/causation from co-occurrence | P0 | Implemented — awaiting verification |
| NFR-12 | Evidence text treated as untrusted data | P0 | Implemented — awaiting verification |
| NFR-13 | No tests until owner authorizes | P0 | Enforced (testing_authorized=false) |
| NFR-14 | No force-push / no discard of uncommitted work | P0 | Enforced by policy |
| NFR-15 | No new technologies without justification | P1 | Enforced by policy |
