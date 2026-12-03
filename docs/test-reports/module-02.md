# Module 02 — Canonical Records, PostgreSQL Schema, Demo Authentication and RLS Report

**Module:** `02 — Canonical records, PostgreSQL schema, demo auth, RLS`  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Date:** `2026-12-03`  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo`  

---

## 1. Implemented Deliverables

1. **SQLAlchemy 2.0 Canonical Schema (`backend/app/storage/models.py`):**
   - `workspaces`, `principals`, `access_scopes`, `source_mappings`, `sync_status`, `source_records`, `source_revisions`, `jira_issues`, `delivery_events`, `chunks` (with `TSVECTOR` + GIN index), `index_jobs`.
   - Foreign keys, uniqueness constraints (`uq_principal_ws_scope`, `uq_source_mapping_scope`, `uq_sync_status_ws_source`, `uq_source_record_ext`, `uq_record_version_hash`, `uq_jira_issue_ws_key`), and relational indexes.
2. **Alembic Migrations (`backend/alembic.ini`, `backend/migrations/`):**
   - `migrations/env.py` executes strictly under `MIGRATION_DATABASE_URL` (`sarathi_owner`).
   - Revision `0001_canonical_schema_and_rls` creates all 11 canonical tables and enables + forces PostgreSQL Row-Level Security on all 8 workspace-scoped tables.
3. **Deterministic IDs & Content Hashing (`backend/app/storage/ids.py`):**
   - UUIDv5 helpers (`deterministic_record_id`, `deterministic_revision_id`, `deterministic_chunk_id`, `deterministic_principal_id`) and `sha256_text`.
4. **Transaction-Local RLS Context (`backend/app/storage/rls.py`):**
   - `set_rls_context` uses `set_config(..., is_local=true)` (`SET LOCAL`) so connection-pool reuse never leaks authorization across transactions.
   - `clear_rls_context` resets `app.workspace_id` and `app.scope_keys` to `''` (fail closed).
5. **Parameterized Repository & Bounded Worker (`backend/app/storage/repository.py`):**
   - `upsert_source_record_revision` (idempotent deduplication + immutable revision replacement), `tombstone_source_record`, `get_authorized_evidence`, `list_authorized_workspaces`, and `enqueue_bounded_job` (`MAX_CONCURRENT_JOBS=1`).
6. **Demo Authentication & Server-Controlled Authorization (`backend/app/auth/service.py`, `backend/app/api/routes.py`):**
   - Two synthetic workspaces (`demo-payment`, `demo-restricted`) and two demo principals (`demo-analyst`, `demo-sec-lead`) with separate `access_scopes`.
   - HMAC-SHA256 signed demo tokens via `POST /api/v1/demo/session`, `GET /api/v1/workspaces`, and `GET /api/v1/evidence/{record_id}`.

---

## 2. Database Migration & RLS Verification

- **Alembic status (`python -m alembic current`):** `0001_canonical_schema_and_rls (head)` (exit code `0`).
- **Verified RLS Policies (`pg_class` + `pg_policies`):**
  - `chunks`: `rls_enabled=t`, `rls_forced=t`, policy `chunks_ws_scope_isolation`
  - `source_records`: `rls_enabled=t`, `rls_forced=t`, policy `source_records_ws_scope_isolation`
  - `source_revisions`: `rls_enabled=t`, `rls_forced=t`, policy `source_revisions_ws_isolation`
  - `source_mappings`: `rls_enabled=t`, `rls_forced=t`, policy `source_mappings_ws_isolation`
  - `sync_status`: `rls_enabled=t`, `rls_forced=t`, policy `sync_status_ws_isolation`
  - `jira_issues`: `rls_enabled=t`, `rls_forced=t`, policy `jira_issues_ws_isolation`
  - `delivery_events`: `rls_enabled=t`, `rls_forced=t`, policy `delivery_events_ws_isolation`
  - `index_jobs`: `rls_enabled=t`, `rls_forced=t`, policy `index_jobs_ws_isolation`

---

## 3. Acceptance-Criteria Audit Matrix

| Requirement | Executed Test Case | Verified Assertion |
|---|---|---|
| Fresh isolated database migration | `test_alembic_migration_on_fresh_database` | Creates `sarathi_m02_migration_test`, runs `alembic upgrade head` as `sarathi_owner`, verifies all 11 tables |
| Transaction rollback | `test_repository_lifecycle_rollback_revisions_and_tombstone` | Forces `RuntimeError` inside `session.begin()`, asserts `SourceRecord` is `None` |
| Unauthorized `SELECT`, `INSERT`, `UPDATE`, `DELETE` | `test_rls_isolation_fail_closed_and_pool_reuse` | Cross-workspace `SELECT` excludes `rec_sec.id`, `INSERT` raises `ProgrammingError`, `UPDATE` & `DELETE` have `rowcount == 0` |
| Connection-pool authorization isolation | `test_rls_isolation_fail_closed_and_pool_reuse` | `pool_size=1, max_overflow=0` reuses same physical connection; next transaction without `set_rls_context` returns `[]` |
| Missing & empty RLS context fails closed | `test_rls_isolation_fail_closed_and_pool_reuse` | Both unset `app.workspace_id` and `clear_rls_context` return `[]` |
| RLS enforcement with app filters disabled | `test_rls_isolation_fail_closed_and_pool_reuse` | Raw `SELECT id FROM source_records` (no `WHERE`) returns only `demo-payment` rows |
| Caller-supplied workspace IDs cannot escalate | `test_api_demo_auth_and_caller_cannot_escalate_workspace` | `demo-analyst` requesting `?workspace_id=demo-restricted` returns `403` |
| Source revision replacement & tombstone | `test_repository_lifecycle_rollback_revisions_and_tombstone` | v2 deactivates v1; `tombstone_source_record` sets `is_deleted=True` and `get_authorized_evidence` returns `None` |
| Runtime role cannot assume privileged roles | `test_rls_isolation_fail_closed_and_pool_reuse`, `test_health_ready_against_real_postgresql` | `SET ROLE postgres_admin`, `SET ROLE sarathi_owner`, and `ALTER TABLE ... DISABLE ROW LEVEL SECURITY` raise `ProgrammingError`; `tableowner = 'sarathi_app'` is `[]`; `role_is_safe is True` |
| Demo auth cannot grant unauthorized identity/workspace | `test_api_demo_auth_and_caller_cannot_escalate_workspace` | Missing/forged Bearer token -> `401`; `postgres_admin`/`unknown-user` login -> `401`; `demo-analyst` workspaces == `["demo-payment"]` |

---

## 4. Tests & Regression Results

| Check | Command | Exit Code | Result |
|---|---|---|---|
| **Backend unit + integration + security tests (Module 01 + 02)** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m pytest -q -v` (in `backend/`) | `0` | **13 passed, 0 failed, 0 skipped** (`test_canonical_and_rls.py`: 5 passed; `test_health_and_config.py`: 8 passed) |
| **Fresh DB Alembic migration test** | `test_alembic_migration_on_fresh_database` (inside `pytest`) | `0` | Passed against isolated `sarathi_m02_migration_test` DB as `sarathi_owner` |
| **Backend lint** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m ruff check .` (in `backend/`) | `0` | `All checks passed!` |
| **Frontend lint (Module 01 regression)** | `npm run lint` (in `frontend/`) | `0` | Passed |
| **Frontend typecheck (Module 01 regression)** | `npm run typecheck` (in `frontend/`) | `0` | Passed |
| **Frontend tests (Module 01 regression)** | `npm run test` (`vitest run` in `frontend/`) | `0` | **2 passed, 0 failed** |
| **Frontend build (Module 01 regression)** | `npm run build` (`tsc -b && vite build` in `frontend/`) | `0` | Built `dist/` in `1.61s` |

---

## 4. Observed Memory Footprint

- **PostgreSQL 16.15 (6 processes):** ~`75.5 MB` total WorkingSet
- **System Free RAM:** `0.89 GB` free of `7.69 GB` total
- No embedding, reranking, or LLM models loaded (deferred per module boundaries).

---

## 5. Known Limitations & Remaining Scope

- Ingestion adapters (GitHub, Teams, Jira), chunking, embeddings, retrieval, entity linking, and Gemini/Ollama generation are intentionally not implemented yet (Modules 03–08).
- `demo_session_secret` uses a local dev default in `Settings` for fixture mode; production rollout would require external secret injection and enterprise SSO.

---

## 6. Gate Status

- **Status:** `PASSED — AWAITING HUMAN APPROVAL`
- **Next Module (not started):** `Module 03 — Three ingestion adapters and fixtures`
- **Approval Required:** **`GREEN SIGNAL MODULE 02`**
