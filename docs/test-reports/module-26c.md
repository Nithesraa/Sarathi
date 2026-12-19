# Module 26C Test Report — Final Manager Demonstration & Project Documentation

**Status:** `APPROVED` (`GREEN SIGNAL MODULE 26C` — Independent development and live synthetic acceptance complete; company integration and production acceptance pending.)
**Date:** 2026-12-19
**Branch:** `feature/sarathi-teams-production`

## 1. Live Local Stack Verification (Running)
All 5 local services were started, verified, and left running on localhost:
- **PostgreSQL 16.15 + pgvector 0.8.6:** `127.0.0.1:5432` (`sarathi_app` restricted runtime role, forced RLS active)
- **FastAPI Backend:** `http://127.0.0.1:8000` (`/health/ready` -> `status: ready`, `mode: fixture`, `hardware_profile: C_ULTRA_LITE`, `llm: gemini:gemini-3.5-flash-lite`)
- **React Frontend:** `http://127.0.0.1:5173` (Vite v6.4.6)
- **Microsoft Teams Bot:** `http://127.0.0.1:3978`
- **Microsoft 365 Agents Playground:** `http://127.0.0.1:56150`

## 2. Live Synthetic Source Verification (`demo-payment`)
Verified via `/api/v1/overview?workspace_id=demo-payment` and read-only `sync_and_index_live` (`0` external writes):
- **GitHub:** `35` records (`11` commits, `1` PR `#1`, `2` commit statuses, `2` simulated deployments: `staging: success`, `production: failure`)
- **Teams (Synthetic Fixtures):** `3` conversations (`10` message chunks)
- **Jira:** `25` records (`9` live synthetic issues `PAY-1`–`PAY-9` mapped to `PAY-104`–`PAY-112`, `2` comments, `7/7` extracted & indexed attachments across `qa-acceptance.md`, `checkout-timeout-error.png` `ocr_tesseract`, `client-feedback.docx` `docx_text`, `gateway-errors.csv` `csv_text`, `merchant-requirements.pdf` `hybrid_pdf` 2 pages, `payment-notes.txt` `native_text`, `staging-webhook-log.jpg` `ocr_tesseract`)
- **Chunks & Episodes:** `84/84` ready chunks, `9` delivery episodes

## 3. Browser E2E Demonstration (React Dashboard + Agents Playground)
All 9 requested questions succeeded with zero errors or missing fields:
1. `What changes were committed for PAY-104?` (`2.39 s`) -> Cited commit `413edd76` (`src/gateway_retry.py`) `[E4]`.
2. `Has PAY-104 been deployed to production?` (`0.03 s`, exact SQL lookup, `0` Gemini calls) -> Reported simulated `production: failure` (`413edd76`) `[E1]` and simulated `staging: success` `[E2]`. Also verified in Agents Playground Adaptive Card.
3. `What is the staging deployment status of PAY-104?` (`0.02 s`, exact SQL lookup, `0` Gemini calls) -> Reported simulated `staging: success` and `production: failure` `[E1, E2]`.
4. `What feedback did the client provide for PAY-104?` (`2.28 s`) -> Cited `client-feedback.docx` `[E1]` and Jira comment by `Nithesraa (client)` `[E2]`, separating reported statements from recorded facts.
5. `What error is shown in checkout-timeout-error.png attached to PAY-104?` (`1.11 s`) -> OCR text `PAY-104 CHECKOUT TIMEOUT 504`, `SANDBOX CREDENTIALS MISSING`, `RETRY BACKOFF REQUIRED` (`[Page 1 | ocr_tesseract | conf=92.5]`) `[E1]`. Also verified in Agents Playground Adaptive Card.
6. `What requirements are mentioned in merchant-requirements.pdf?` (`4.48 s`) -> Cited HMAC-SHA256 webhook signature requirement and scanned addendum QA approval requirement `[E1, E2]`.
7. `What feedback is documented in client-feedback.docx?` (`3.31 s`) -> Cited 504 gateway timeout recovery requirement `[E1]`.
8. `Why is PAY-104's Friday release at risk?` (`2.98 s`) -> Correlated GitHub Risk & Escalation Policy `[E1]` + Teams blocker `[E4]`.
9. `Is PAY-104 ready for production release?` (`1.39 s`) -> Correlated Jira `In Progress` `[E4]` + GitHub release gate `[E1]` + Teams blocker `[E5]`, concluding not ready for production. Also verified in Agents Playground Adaptive Card.

## 4. Captured Screenshots (9/9)
Saved in `docs/test-reports/screenshots/`:
- `26c-01-react-overview.png` — React Overview with live source counts
- `26c-02-react-github-deployment.png` — React simulated production & staging deployment status
- `26c-03-react-evidence-github.png` — Evidence Drawer for GitHub Deployment (`413edd76`, simulated notice, GitHub API URL)
- `26c-04-react-jira-ocr.png` — React Jira PNG OCR answer (`checkout-timeout-error.png`)
- `26c-05-react-evidence-jira-attachment.png` — Evidence Drawer for Jira OCR attachment (`checkout-timeout-error.png`, Page 1, `ocr_tesseract`, `conf=92.5`, Jira URL)
- `26c-06-react-cross-source.png` — React cross-source answer (`Is PAY-104 ready for production release?`)
- `26c-07-teams-github-deployment.png` — Agents Playground Adaptive Card for simulated production/staging deployments
- `26c-08-teams-jira-attachment.png` — Agents Playground Adaptive Card for Jira OCR attachment
- `26c-09-teams-cross-source.png` — Agents Playground Adaptive Card for cross-source readiness
- `26c-10-teams-jira-client-feedback.png` — Agents Playground Adaptive Card for `What feedback did the client provide for PAY-104?` (`[E1]` `client-feedback.docx`, `[E2]` Jira comment `10033`)
- `26c-11-teams-github-commits.png` — Agents Playground Adaptive Card for `What changes were committed for PAY-104?` (`[E1]` live commit `413edd76`, zero fixture `c1a2b3d4` or PR `#42`)

## 4A. Regression Root Causes & Fixes (2026-12-19)
- **Root Cause 1 (Ingestion Tombstone Leak):** Calling `POST /api/v1/ingestions` triggered `run_connector_ingestion` with `authoritative_snapshot=True` for `github` and `jira`, tombstoning (`is_deleted=True`) secondary records sharing `source_type` (`gh-commit:*`, `gh-pr:*`, `gh-wf:*`, `gh-check:*`, `gh-deploy:*`, `jira-comment:*`, `jira-attachment:*`, `jira-attachment-text:*`).
  - **Fix:** Added `_is_secondary_pipeline_record` in [ingestion.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/connectors/ingestion.py) + regression test `test_primary_ingestion_preserves_secondary_activity_and_attachment_records` in [test_module25_complete_rag_integration.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/tests/test_module25_complete_rag_integration.py).
- **Root Cause 2 (Stale Fixture Activity & Shared Test DB):** `persist_github_activity_bundle` in [github_activity.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/connectors/github_activity.py) only reconciled `GitHubCommit` rows and left orphaned `gh-commit:*`, `gh-pr:*`, `gh-check:*`, and `gh-deploy:*` `SourceRecord`s (`c1a2b3d4`, PR `#42`) active, while `pytest` ran directly against the live `sarathi` database.
  - **Fix:** Updated `persist_github_activity_bundle` to tombstone all stale `gh-commit:*`/`gh-pr:*`/`gh-wf:*`/`gh-check:*`/`gh-deploy:*` `SourceRecord`s via `tombstone_source_record`; preserved deployment conflicts in [episodes.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/delivery/episodes.py); and added [conftest.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/tests/conftest.py) to isolate all `pytest` runs onto `sarathi_test`.
- **Re-verification:**
  - Full backend regression on isolated `sarathi_test`: `ruff check .` (`All checks passed!`) + `pytest -q --tb=short` → **`72 passed, 1 warning`** (including `test_partial_sync_failure_does_not_delete_and_non_synthetic_provenance_marked`, confirming failed/partial API scans do not delete valid source records).
  - Live `sarathi` DB confirmed unaffected after full `pytest` run (`16` active `gh-*`, `2` `jira-comment`, `7` `jira-attachment-text`).
  - Data Sources UI `Sync All Sources` completed with `Tombstones: 0` across GitHub (`7`), Teams (`3`), and Jira (`9`).
  - Both React `Ask Sarathi` and Microsoft 365 Agents Playground re-verified post-sync (`413edd76` commit + `client-feedback.docx` + Jira comment `10033`).

## 5. Regression Suites & Security Checks
- **Backend:** `ruff check .` (`All checks passed!`) + `pytest -q --tb=short` -> **`71 passed, 1 warning in 188.10s`** (after fixing `MultipleResultsFound` in `backend/app/jobs/queue.py`).
- **Teams Bot:** `ruff check .` (`All checks passed!`) + `pytest -v` -> **`13 passed, 7 warnings in 9.16s`**.
- **Frontend:** `npm run lint` + `npm run typecheck` + `npx vitest run tests --pool=forks --poolOptions.forks.singleFork` -> **`4 passed (4)`**.
- **Credential & Boundary Check:** `SEED_TOKENS_PRESENT=0` in `.env`; no paid services, no external writes, no secret exposure.
- **Pending External Items (Unchanged):** Company Entra registration (`403 Forbidden`), Teams app sideloading/channel approval, Microsoft Graph `ChannelMessage.Read.Group` consent, and GitHub Checks API (`403` on fine-grained PAT; commit statuses + simulated deployments explicitly labelled as simulated pilot evidence).

## 6. Documentation Updated
- [README.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/README.md)
- [docs/architecture.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/architecture.md)
- [docs/api-contract.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/api-contract.md)
- [docs/production-deployment-guide.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/production-deployment-guide.md)
- [docs/manager-live-demo-guide.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/manager-live-demo-guide.md)
- [docs/final-project-handover.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/final-project-handover.md)
- [PROGRESS.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/PROGRESS.md)
