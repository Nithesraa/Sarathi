# Module 07 — Entity Linking and Delivery Episodes Report

**Module:** `07 — Entity linking and delivery episodes`  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Date:** `2026-12-03`  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo`  

---

## 1. Implemented Deliverables

1. **Alembic Migration `0003_entities_and_episodes` (`backend/migrations/versions/0003_entities_and_episodes.py`):**
   - Created `entities`, `entity_links`, `delivery_episodes`, and `episode_evidence` with foreign keys, uniqueness constraints, indexes, `ENABLE` + `FORCE ROW LEVEL SECURITY`, and `sarathi_app` grants.
   - Added `Entity`, `EntityLink`, `DeliveryEpisode`, and `EpisodeEvidence` ORM models in `backend/app/storage/models.py`.
2. **Deterministic Entity Extraction & Cross-Source Linking (`backend/app/delivery/linking.py`):**
   - Extracts `issue`, `person` (Jira assignee only), `document`, and `conversation` entities per workspace/scope.
   - Links only on exact `(workspace_id, project_key, issue_key)` / explicit Jira dependencies; mismatched-project mentions stay `unverified_candidate`, and shared personal names never create verified links.
3. **Deterministic Delivery Episode Synthesis & API (`backend/app/delivery/episodes.py`, `backend/app/api/routes.py`):**
   - Builds issue-centric episodes separating `recorded_state`, `intended_requirements`, `explicit_commitments`, `reported_blockers`, `dependencies`, `historical_changes`, `conflicts`, `inferred_risks` (never claiming release failed without evidence), and `proposed_actions` (human-decided only).
   - `list_authorized_episodes` revalidates `access_scope_key`, `is_deleted`, and `is_active` for every supporting `EpisodeEvidence` row and suppresses derived claims if backing evidence becomes inaccessible.
   - Added `GET /api/v1/episodes` supporting `workspace_id`, `issue_key`, `project_key`, and `source_type` filters.

---

## 2. Measured Counts, Latency & Representative `PAY-104` Episode

- **Entities extracted (`demo-payment`):** GitHub `7`, Teams `3`, Jira `14` (total `24`)
- **Entity links (`demo-payment`):** `17` verified links (`5` cross-source links), `0` unverified candidates in clean fixture corpus
- **Delivery episodes (`demo-payment`):** `9` (`PAY-104`..`PAY-112`)
- **Processing latency:** `262.31 ms` (extract + link + build episodes + read)
- **Peak RAM (`PeakWorkingSet64`):** `73.71 MB` (zero LLM/embedding models loaded)
- **Representative `PAY-104` Episode:**
  - `recorded_state`: `status="In Progress"`, `assignee="Aarav Mehta"`, `due_date="2026-11-27T17:00:00+00:00"`
  - `evidence` roles: `('github', 'requirement')`, `('jira', 'historical_event')`, `('jira', 'recorded_state')`, `('teams', 'blocker')`, `('teams', 'commitment')`
  - `conflicts`: Jira `In Progress` vs Teams/Jira active blocker (`1+` report)
  - `inferred_risks`: `"Delivery of PAY-104 is at risk because required verification/testing is blocked; this is a risk inference, not a confirmed release failure."`
  - `proposed_actions`: `"Ask Aarav Mehta and QA to confirm blocker resolution ETA before release promotion."`

---

## 3. Acceptance-Criteria Audit Matrix

| Requirement | Executed Test Case | Verified Assertion |
|---|---|---|
| Cross-source `PAY-104` episode, idempotency, API, cross-ws isolation | `test_cross_source_pay104_episode_linking_and_idempotency` | Evidence covers `github`, `teams`, `jira`; repeat build yields same count; `SEC-201` excluded; `/api/v1/episodes` enforces `403` on `demo-restricted` |
| False link prevention, ambiguous project, multi-issue doc | `test_false_link_prevention_ambiguous_project_and_multi_issue_doc` | Shared personal name creates `0` links; `OTHERPROJ` links stay `unverified_candidate` |
| Same-ws ACL, tombstone invalidation, permission revocation | `test_episode_acl_isolation_tombstone_invalidation_and_revocation` | `other-scope` blocker excluded from `summary` & `evidence`; revoked scope returns `403` |

---

## 4. Tests & Regression Results

| Check | Command | Exit Code | Result |
|---|---|---|---|
| **Backend unit + integration + model + security tests (Modules 01–07)** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m pytest -q -v` (in `backend/`) | `0` | **37 passed, 0 failed, 0 skipped** |
| **Backend lint** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m ruff check .` (in `backend/`) | `0` | `All checks passed!` |
| **Frontend lint, typecheck, test, build (Module 01 regression)** | `npm run lint && npm run typecheck && npm run test && npm run build` (in `frontend/`) | `0` | **2 passed, 0 failed**; built in `1.76s` |

---

## 5. Known Limitations & Remaining Scope

- Grounded answer generation (pluggable Gemini free tier / optional Ollama) and citation validation are deferred to Module 08.

---

## 6. Gate Status

- **Status:** `PASSED — AWAITING HUMAN APPROVAL`
- **Next Module (not started):** `Module 08 — Pluggable LLM generation and complete backend`
- **Approval Required:** **`GREEN SIGNAL MODULE 07`**
