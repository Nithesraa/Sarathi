# Module 04 — Source-Aware Hybrid Chunking Report

**Module:** `04 — Source-aware chunking`  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Date:** `2026-12-03`  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo`  

---

## 1. Implemented Deliverables

1. **Dual-Tokenizer Budgeter (`backend/app/chunking/token_budget.py`):**
   - Uses actual `tokenizers.Tokenizer` (`tokenizer.json` only, zero PyTorch, zero model weights) cached in `D:\sarathi-cache\huggingface` for both `BAAI/bge-small-en-v1.5` (512 max) and `cross-encoder/ms-marco-MiniLM-L-6-v2` (512 max).
   - Derived effective child max: `440` tokens (`min(440, 512 - 64 - 4, 512 - 4)`), accounting for contextual prefixes and special tokens.
   - Explicit query-budget policy: queries exceeding `64` tokens raise `QueryBudgetExceededError` (never silently truncated).
2. **Source-Aware Chunkers (`backend/app/chunking/`):**
   - `common.py`: `ChunkCandidate`, deterministic UUIDv5 IDs, SHA-256 `content_hash`, entity key extraction, hierarchical recursive token splitter (`recursive_token_split`).
   - `github_chunker.py`: `markdown-it-py` AST + table plugin preserving heading hierarchy, code fences, lists, tables, and 1-based source line spans (`line_start`–`line_end`).
   - `teams_chunker.py`: Thread grouping (`reply_to_id` chains, including delayed replies across >30-min gaps), temporal grouping (`30`-min gap), soft-deleted message exclusion, and recursive splitting for oversized messages.
   - `jira_chunker.py`: Issue-isolated parent + separate `issue_field`, `comment`, and `event` chunks, keeping current state separate from historical changelog events.
3. **PostgreSQL Persistence & Chunk Explorer API (`backend/app/chunking/service.py`, `backend/app/api/routes.py`):**
   - `chunk_workspace_records` persists parent & child chunks with `index_state='pending'`, skips already-chunked revisions (zero duplicates), deactivates stale/tombstoned chunks, and propagates server-controlled `is_synthetic` provenance.
   - `GET /api/v1/chunks`: paginated, source/type-filtered endpoint enforced by `authorize_workspace_access` + PostgreSQL RLS.

---

## 2. Per-Source Chunking Metrics (`demo-payment` Fixture Corpus)

| Source | Records Processed | Parents Created | Child Chunks | Techniques Applied | Min Tokens | Max Tokens | Avg Tokens | Oversized / Truncated | Repeat Duplicates |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|
| **GitHub** | 6 | 6 | 10 | `markdown_structural` | 67 | 148 | 114.2 | 0 | 0 |
| **Teams** | 3 | 3 | 10 | `teams_thread`, `teams_thread_recursive` | 122 | 239 | 156.1 | 0 | 0 |
| **Jira** | 9 | 9 | 14 | `jira_field_boundary`, `jira_comment_boundary`, `jira_event_boundary` | 57 | 123 | 81.9 | 0 | 0 |

*(Note: `demo-restricted` also generated 2 GitHub, 1 Teams, and 2 Jira parents with 0 oversized chunks; total chunking + DB persistence time for `demo-payment` was under 1s.)*

### Representative Real Chunk Outputs
- **GitHub (`docs/analytics-export.md`):**
  - *Original text:* `# Analytics CSV Export Pipeline\n\nThe weekly merchant analytics export (\`DATA-302\`) runs every Sunday at 02:00 UTC...`
  - *Contextual prefix + chunk:* `[Source: GitHub | Repo: sarathi-demo/payment-gateway | Project: PAY | Path: docs/analytics-export.md | Section: Analytics CSV Export Pipeline | Lines: 1-3]\n# Analytics...`
- **Teams (`conv-checkout-migration`):**
  - *Original text:* `[2026-11-23T10:00:00Z] Aarav Mehta (CM1): Switched the checkout adapter to use idempotency headers as requested in PAY-105.`
  - *Contextual prefix + chunk:* `[Source: Teams | Channel: #checkout-migration-chat | Conv: conv-checkout-migration | Messages: CM1,CM2 | Authors: Aarav Mehta, Sneha Kulkarni]\n[2026-11-23T10:00...`
- **Jira (`PAY-106` comment):**
  - *Original text:* `Follow-up sent to partner onboarding; no credentials received yet.`
  - *Contextual prefix + chunk:* `[Source: Jira | Issue: PAY-106 | Comment: C-106-1 | Author: Kavita Rao (EM) | Time: 2026-11-25T09:00:00Z]\nFollow-up sent to partner onboarding; no credentials received yet.`

---

## 3. Acceptance-Criteria Audit Matrix

| Requirement | Executed Test Case | Verified Assertion |
|---|---|---|
| GitHub headings, code/table/list, line refs, recursive split | `test_github_markdown_headings_code_table_lines_and_recursive_split` | Hierarchy, 1-based line spans, intact table & code fence, `markdown_structural_recursive`, all fit `budgeter.fits_limits` |
| Teams threads, delayed replies, 30-min gap, deleted, oversized | `test_teams_threads_delayed_replies_temporal_gap_deleted_and_oversized` | Delayed `M4` stays with `M1`–`M2`; `M3` deleted excluded; oversized `M5` split cleanly |
| Jira issue boundaries, fields, comments, changelog separation | `test_jira_issue_isolation_fields_comments_and_changelog_separation` | Separate `issue_field`, `comment`, `event` chunks; `CHG-1` excluded from `issue_field` |
| Actual tokenizer limits & no silent truncation | `test_oversized_query_raises_explicit_budget_error_never_truncates` + all chunk tests | Query > 64 tokens raises `QueryBudgetExceededError`; 0 oversized child chunks |
| DB persistence, idempotency, tombstones, ACL, RLS, `/api/v1/chunks` | `test_postgres_chunking_idempotency_revisions_tombstones_acl_and_api` | Repeat run creates 0 chunks; `other-scope` isolated; tombstone sets `is_active=False`; `/api/v1/chunks` paginated & RLS-enforced |

---

## 4. Tests & Regression Results

| Check | Command | Exit Code | Result |
|---|---|---|---|
| **Backend unit + integration + security tests (Modules 01–04)** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m pytest -q -v` (in `backend/`) | `0` | **24 passed, 0 failed, 0 skipped** |
| **Backend lint** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m ruff check .` (in `backend/`) | `0` | `All checks passed!` |
| **Frontend lint, typecheck, test, build (Module 01 regression)** | `npm run lint && npm run typecheck && npm run test && npm run build` (in `frontend/`) | `0` | **2 passed, 0 failed**; built in `1.77s` |

- **Observed Memory:** System Free RAM `1.11 GB` of `7.69 GB` total (zero PyTorch or model weights loaded).

---

## 5. Known Limitations & Remaining Scope

- Embeddings (`BAAI/bge-small-en-v1.5`), pgvector storage, and FTS `tsvector` population are deferred to Module 05 (`index_state` remains `pending`).
- Retrieval, RRF, cross-encoder reranking, entity linking, and Gemini/Ollama generation are deferred to Modules 06–08.

---

## 6. Gate Status

- **Status:** `PASSED — AWAITING HUMAN APPROVAL`
- **Next Module (not started):** `Module 05 — Embeddings, pgvector storage and full-text indexing`
- **Approval Required:** **`GREEN SIGNAL MODULE 04`**
