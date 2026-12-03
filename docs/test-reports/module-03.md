# Module 03 — Three-Source Ingestion Adapters and Fixtures Report

**Module:** `03 — Three ingestion adapters and fixtures`  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Date:** `2026-12-03`  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo`  

---

## 1. Implemented Deliverables

1. **Normalization Parsers (`backend/app/normalization/parsers.py`):**
   - `extract_markdown_title`, `clean_teams_html` (`BeautifulSoup4`, strips HTML tags while preserving `@mentions`, links, and readable text), `adf_to_text` (Atlassian Document Format recursive converter), and `parse_iso_datetime`.
2. **Connector Contract & Safety Guards (`backend/app/connectors/base.py`):**
   - `BaseConnector.fetch(scope, cursor) -> ConnectorResult`
   - `safe_read_utf8` (path-traversal protection, `1 MiB` file size limit, strict UTF-8 validation)
   - `request_with_retry` (`httpx` bounded timeout + `429 Retry-After` backoff)
3. **Three Source Adapters:**
   - **GitHub (`backend/app/connectors/github.py`):** `GitHubFixtureConnector` (Markdown fixtures/local checkouts) + `GitHubLiveConnector` (read-only Contents API, `live_unverified`).
   - **Microsoft Teams (`backend/app/connectors/teams.py`):** `TeamsFixtureConnector` (structured JSON export) + `TeamsLiveConnector` (read-only Graph v1.0 `/chats/{id}/messages` with `@odata.nextLink` pagination, `live_unverified`).
   - **Jira (`backend/app/connectors/jira.py`):** `JiraFixtureConnector` (structured JSON with ADF, comments, links, changelogs) + `JiraLiveConnector` (read-only REST v3 `/rest/api/3/search/jql`, `live_unverified`).
4. **Interconnected Synthetic Fixtures (`fixtures/`):**
   - **GitHub:** 8 Markdown docs (6 in `demo-payment`, 2 in `demo-restricted`), including `docs/payment-release.md`, `docs/qa-acceptance-criteria.md` (semantic paraphrase), `docs/checkout-v1-legacy.md` (superseded conflicting policy), distractors (`auth-architecture.md`, `analytics-export.md`), and restricted `PAY-104` audit doc.
   - **Teams:** 4 conversations / 26 messages (3 conversations / 22 messages in `demo-payment`, 1 / 4 in `demo-restricted`), including `T1`–`T4` release standup, delayed reply `T5`, soft-deleted `T8`, edited messages, HTML formatting, semantic paraphrases, and restricted `PAY-104` security chat.
   - **Jira:** 11 issues (9 in `demo-payment`: `PAY-104`..`PAY-112`; 2 in `demo-restricted`: `PAY-104`, `SEC-201`), with ADF descriptions, comments, links, and changelogs.
5. **Ingestion Service & API Routes (`backend/app/connectors/ingestion.py`, `backend/app/api/routes.py`):**
   - `GET /api/v1/sources`, `POST /api/v1/ingestions` (`202 Accepted`), `GET /api/v1/jobs/{job_id}`.
   - Server-controlled `is_synthetic` provenance (`Workspace.is_synthetic` flipped to `False` if non-synthetic data is ingested, preventing Gemini processing).

---

## 2. Source-Wise & Database Ingestion Counts

- **`demo-payment` (`payment-reader`):**
  - GitHub: `6` active fixture records (`sarathi-demo/payment-gateway:*`)
  - Teams: `3` active conversation records (`22` messages total)
  - Jira: `9` active issue records (`PAY-104`..`PAY-112`)
  - Repeat ingestion result: `new_revisions = 0` across all 3 sources (zero duplicates).
- **`demo-restricted` (`security-reader`):**
  - GitHub: `2` active fixture records
  - Teams: `1` active conversation record (`4` messages)
  - Jira: `2` active issue records (`PAY-104`, `SEC-201`)

### Representative Normalized Records Verified
- **GitHub (`docs/payment-release.md`):** Preserves title, repository, relative path, revision hash, and raw Markdown separately from normalized text.
- **Teams (`conv-pay-release`):** HTML `<p>`, `<strong>`, `<at>` stripped cleanly in `normalized_text` while preserving `@Kavita Rao`, `(T2 (reply to T1))`, `[Message deleted]`, and raw `body_html` in `raw_payload`.
- **Jira (`PAY-104`):** `JiraIssueState` stores current `status="In Progress"`, `assignee="Aarav Mehta"`; `DeliveryEvent` stores `3` chronological events (`1` comment + `2` changelog transitions).

---

## 3. Acceptance-Criteria Audit Matrix

| Requirement | Executed Test Case | Verified Assertion |
|---|---|---|
| GitHub, Teams, Jira fixture ingestion & counts | `test_full_three_source_fixture_ingestion_and_idempotency` | `6` GitHub, `3` Teams, `9` Jira in `demo-payment`; `2`, `1`, `2` in `demo-restricted` (`test_cross_workspace_isolation_...`) |
| Repeat ingestion without duplicates | `test_full_three_source_fixture_ingestion_and_idempotency` | Second `POST /api/v1/ingestions` returns `new_revisions == 0` for all 3 sources |
| Edited records & tombstone deletion | `test_edit_creates_revision_and_deletion_creates_tombstone` | Edit creates `new_revisions == 1`; file removal creates `tombstoned_records >= 1` |
| Teams HTML cleaning, reply preservation, deleted msg | `test_full_three_source_fixture_ingestion_and_idempotency` | `<p>` removed, `@Kavita Rao` & `(T2 (reply to T1))` & `[Message deleted]` preserved; raw HTML kept in `raw_payload` |
| Jira current state vs changelog separation | `test_full_three_source_fixture_ingestion_and_idempotency` | `JiraIssueState` (`In Progress`, `Aarav Mehta`) separate from 3 `DeliveryEvent` rows |
| Malformed JSON, invalid UTF-8, oversized, path traversal | `test_malformed_utf8_oversized_and_path_traversal_rejected` | All 4 raise `ConnectorError` |
| Pagination, 429 retry, `live_unverified` mode | `test_mocked_live_connectors_pagination_and_429_retry` | `httpx.MockTransport` tests 429 retry, `@odata.nextLink` / `nextPageToken`, and `is_synthetic is False` |
| Partial sync failure without accidental deletion | `test_partial_sync_failure_does_not_delete_and_non_synthetic_provenance_marked` | Failed fetch keeps existing `>= 6` GitHub records and writes `SyncStatus.last_error` |
| Non-synthetic provenance blocks Gemini eligibility | `test_partial_sync_failure_does_not_delete_and_non_synthetic_provenance_marked` | Non-synthetic connector sets `Workspace.is_synthetic = False` |
| Cross-workspace isolation & permission revocation | `test_cross_workspace_isolation_same_issue_key_and_permission_revocation` | `demo-analyst` gets `403` on `demo-restricted`; revoked `access_scopes` immediately returns `403` |

---

## 4. Tests & Regression Results

| Check | Command | Exit Code | Result |
|---|---|---|---|
| **Backend unit + integration + security tests (Modules 01–03)** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m pytest -q -v` (in `backend/`) | `0` | **19 passed, 0 failed, 0 skipped** (`test_ingestion_adapters.py`: 6, `test_canonical_and_rls.py`: 5, `test_health_and_config.py`: 8) |
| **Backend lint** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m ruff check .` (in `backend/`) | `0` | `All checks passed!` |
| **Frontend lint (Module 01 regression)** | `npm run lint` (in `frontend/`) | `0` | Passed |
| **Frontend typecheck (Module 01 regression)** | `npm run typecheck` (in `frontend/`) | `0` | Passed |
| **Frontend tests (Module 01 regression)** | `npm run test` (`vitest run` in `frontend/`) | `0` | **2 passed, 0 failed** |
| **Frontend build (Module 01 regression)** | `npm run build` (`tsc -b && vite build` in `frontend/`) | `0` | Built `dist/` in `1.71s` |

---

## 5. Known Limitations & Remaining Scope

- Live connectors (`GitHubLiveConnector`, `TeamsLiveConnector`, `JiraLiveConnector`) are tested with `httpx.MockTransport` and explicitly labelled `live_unverified` until tested against an authorized live tenant.
- Chunking, embeddings, retrieval, entity linking, and Gemini/Ollama generation are deferred to Modules 04–08.

---

## 6. Gate Status

- **Status:** `PASSED — AWAITING HUMAN APPROVAL`
- **Next Module (not started):** `Module 04 — Source-aware chunking`
- **Approval Required:** **`GREEN SIGNAL MODULE 03`**
