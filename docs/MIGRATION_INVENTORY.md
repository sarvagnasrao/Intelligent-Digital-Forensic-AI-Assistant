# IDFA migration inventory (001–027)

Reviewed 2026-11-30 by source inspection. **No migration was executed.** All
revisions target SQLite; `batch_alter_table` is used where SQLite cannot ALTER
in place. Execution order is strictly by revision chain below.

| Revision | Parent | Tables / columns / indexes / constraints | SQLite | Downgrade | Data cleanup | Dependencies |
|---|---|---|---|---|---|---|
| 001 | — | Initial schema: `users`, `cases`, `evidence`, `evidence_hashes`, `custody_events`, `examination_jobs`, `examination_results`, `artifacts`, `entities`, `timeline_events`, `findings`, `finding_artifact_links`, `reports`, `audit_events` + indexes | Compatible (native create) | Drops created tables | None | None |
| 002 | 001 | `ai_chat_messages` + case/message indexes | Compatible | `drop_table` | None | 001 |
| 003 | 002 | `evidence` removal columns (`removed_at`, `removed_by_id`, `removal_reason`) via batch | Batch-compatible | Batch drop columns | None | 002 |
| 004 | 003 | `artifact_chunks`, `analysis_jobs`, analysis artifacts/results + indexes | Compatible | Drops analysis tables | None | 003 |
| 005 | 004 | `cases` cloud consent columns via batch (`cloud_ai_consent_at`, `cloud_ai_consent_by_id`) | Batch-compatible | Batch drop columns | None | 004 |
| 006 | 005 | Missing schema indexes (`if_not_exists=True`) | Compatible | Drops the indexes it created | None | 005 |
| 007 | 006 | `physical_devices`, `device_evidence_links` + indexes | Compatible | Drops both tables | None | 006 |
| 008 | 007 | `cases.archived_at` via batch + `ix_cases_archived_at` | Batch-compatible | Batch drop column + index drop | None | 007 |
| 009 | 008 | `cases.cloud_evidence_scope`, `analysis_jobs.cloud_retry_at`, `cloud_plan_ready`, `cloud_analysis_passages` + indexes; backfill via `op.execute` | Compatible (add column/table) | Drops table, **deletes** analysis jobs with `cloud_examination_job_id`, drops columns | Deletes cloud-only analysis job rows on downgrade | 008 |
| 010 | 009 | `embedding_cache` + case/config index | Compatible | `drop_table` | None | 009 |
| 011 | 010 | `case_memories` + case/status index | Compatible | `drop_table` | None | 010 |
| 012 | 011 | `case_memories` correction/rejection columns via batch; `case_memory_leads` + indexes | Batch-compatible | Batch drop columns and table | None | 011 |
| 013 | 012 | `audit_events.previous_hash`, `event_hash`, hash index; `reports.content_hash` | Compatible | Drops columns/index | None | 012 |
| 014 | 013 | `anomaly_observations` + case/artifact indexes | Compatible | `drop_table` | None | 013 |
| 015 | 014 | `credential_indicators` + case/artifact indexes | Compatible | `drop_table` | None | 014 |
| 016 | 015 | `watchlists`, `watchlist_matches` + indexes | Compatible | Drops both tables | None | 015 |
| 017 | 016 | `contradiction_observations` + case index | Compatible | `drop_table` | None | 016 |
| 018 | 017 | `cloud_analysis_cache` + case index and unique constraint | Compatible | `drop_table` | None | 017 |
| 019 | 018 | `contradiction_observations.candidate_key` via batch + index | Batch-compatible | Batch drop column | None | 018 |
| 020 | 019 | `cloud_slot_reservations` + provider/expires indexes | Compatible | `drop_table` | Expired slots are purged at runtime by `reserve_slot`/`renew_slot`, not by the migration | 019 |
| 021 | 020 | `lead_reconsiderations` + case index | Compatible | `drop_table` | None | 020 |
| 022 | 021 | `relationship_supports` + relationship/artifact/evidence indexes | Compatible | `drop_table` | None | 021 |
| 023 | 022 | Unique constraints `(relationship_id, artifact_id)` and `(relationship_id, evidence_id)` via batch | Batch-compatible | Drops both unique constraints | **Deduplicates exact rows** before adding constraints; keeps earliest `created_at`, tie-break lowest `id` | 022 |
| 024 | 023 | CHECK `(artifact_id IS NULL) != (evidence_id IS NULL)` via batch with `copy_from` reflection | Batch-compatible | Drops the CHECK constraint | **Deletes invalid rows** (both sources or neither) and logs counts to the Alembic migration logger; preserves 023 constraints via reflection | 023 |
| 025 | 024 | `anomaly_observations.content_key/status` + index; `credential_indicators.content_key/status` + index; `watchlist_matches.match_key/status` + index; `watchlists.active` via batch | Batch-compatible | Drops columns/indexes | No data deletion. Legacy rows keep NULL keys and `status='active'`; services derive keys on the first scan. Uniqueness is intentionally not enforced to avoid upgrade failures on historical duplicates | 024 |
| 026 | 025 | Rebuilds `relationship_supports` with `artifact_id`/`evidence_id` `ON DELETE CASCADE`; preserves PKs, `created_at`, both unique constraints and the single-source CHECK; recreates three indexes | SQLite table rebuild | Reverse rebuild restores `ON DELETE SET NULL` | All rows copied unchanged; no deletion. Removes the conflict where `SET NULL` could create a neither-source row after source deletion | 025 |
| 027 | 026 | `cloud_destination_consents` table (case, actor, purpose, provider, connection, endpoint, model, scope hash, timestamps, revocation) + four indexes; index names match the model exactly | Compatible (create table/indexes) | **Destructive to consent history**: drops indexes and the table, deleting all grant/revocation rows; case data and audit events are unaffected | No existing data touched on upgrade. Multiple purposes/destinations coexist; revoked rows retained as history | 026 |

## Final readiness confirmation (implementation freeze)

- Actual filenames verified: `026_relationship_support_cascade.py`
  (`revision="026"`, `down_revision="025"`) and
  `027_cloud_destination_consents.py` (`revision="027"`, `down_revision="026"`).
  The chain is continuous through `027`; no duplicate revision or parent exists.
- Model alignment verified: `RelationshipSupport` source FKs use `ON DELETE CASCADE`
  and retain the 023 unique constraints and 024 CHECK; the 026 rebuild preserves
  all of them. `CloudDestinationConsent` columns and the four named indexes match
  migration 027 exactly and the model is registered in `app/db/__init__.py`.
- Destructive downgrades: 009 deletes cloud-only analysis jobs; 023/024/026
  rebuild `relationship_supports` (reverse-order only); 027 drops the consent
  table and all grant/revocation history. None affect case evidence, findings,
  custody or audit records.
- Safe transition: after 027 is applied, legacy case-level consent is no longer
  accepted by any authorization decision. Investigators must explicitly grant
  each required purpose/destination in Settings; a legacy flag never implies a
  new purpose or destination.

## Consolidated assessment

- **Order**: `001 → 002 → … → 027`; no branches or duplicate down_revision values.
- **Existing-database safety**: 003/005/008/012/019 use batch mode; 023 deduplicates
  before unique constraints; 024 purges invalid rows before the CHECK. 009's
  downgrade is destructive to cloud-only analysis jobs by design — downgrade
  should not be used on a case with cloud work unless that loss is accepted.
- **Data preservation**: no upgrade deletes case evidence, findings, audit or
  custody records. Cleanup is limited to duplicate/invalid support rows (023/024)
  and expired slot leases at runtime (020).
- **Foreign keys**: new tables use ORM-level `ForeignKey` declarations; SQLite FK
  enforcement is a connection concern, and the application also removes support
  rows explicitly on artifact/relationship deletion.
- **Published migrations**: no published revision was rewritten in this freeze
  preparation. Any future schema change must add a new revision.
- **Execution**: not performed. Owner-authorized procedure:
  1. Stop the GUI, analysis runner and worker; confirm no SQLite writers remain.
  2. Back up the application database **and WAL/SHM sidecars** to a reviewed
     location; record the SHA-256 and the pre-upgrade `alembic_version`.
  3. Snapshot the configured data folder and verify the case manifest before
     any schema change.
  4. Apply revisions in order with `alembic upgrade head`; capture stdout/stderr
     and the resulting `alembic_version`.
  5. Reopen read-only and inspect `sqlite_master`, foreign keys, indexes and the
     row counts of migrated tables against the backup.
  6. Rollback prerequisite: restore the exact backed-up database+sidecars while
     all processes are stopped, or run `alembic downgrade <target>` only after
     confirming the target downgrade is non-destructive. Revision 009's
     downgrade deletes cloud-only analysis jobs — do not use it on a case with
     cloud work unless that loss is accepted; revisions 023/024/026 rebuild
     tables and must be downgraded in reverse order only.
  7. Record the applied revision, backup digest, operator and outcome in the
     verification record before authorizing runtime checks.
