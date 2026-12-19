# Module 26B Test Report — Live Synthetic Source Verification

**Status:** `APPROVED`
**Date:** 2026-12-19
**Branch:** `feature/sarathi-teams-production`

## 1. Seed Token Removal & Blocked-Record Investigation
- **`.env` verification:** Confirmed `GITHUB_SEED_TOKEN` and `JIRA_SEED_TOKEN` are completely removed (`seed_keys_in_env: []`). Ongoing sync uses `GITHUB_READ_TOKEN` and `JIRA_READ_TOKEN` only.
- **Blocked record `eca59480-2e2b-5409-9a6a-26fb6d1d047e`:** Identified as leftover fixture record `gh-deploy:Nithesraa/sarathi-payment-demo:dep-5002` (`Deployment production (failure) @ c1a2b3d4`). Cleaned leftover fixture deployment rows (`dep-5001`..`dep-5003`) so `demo-payment` retains only live-synced deployments (`8681023006` staging, `8681023394` production).

## 2. Exact SQL Deployment Lookup (Zero Gemini Calls)
- Added `exact_deployment_lookup` route ([router.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/retrieval/router.py), [pipeline.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/retrieval/pipeline.py), [orchestrator.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/generation/orchestrator.py)) bypassing Gemini (`provider: "sql_exact_lookup"`, `model: "none"`).
- Query `"Has PAY-104 been deployed to production?"` returned `status="answered"`, `route="exact_deployment_lookup"`:
  - `production` @ `413edd76`: `failure` (`Simulated rollback: missing partner sandbox credential sign-off`, updated `2026-12-19T09:28:49+05:30`, `https://api.github.com/repos/Nithesraa/sarathi-payment-demo/deployments/8681023394`)
  - `staging` @ `413edd76`: `success` (`Simulated staging smoke check passed`, updated `2026-12-19T09:28:47+05:30`, `https://api.github.com/repos/Nithesraa/sarathi-payment-demo/deployments/8681023006`)

## 3. Attachment Retrieval, Client Feedback & Bounded Live Gemini Verification
- Added `title` and `file=<filename> page=<page_number>` metadata in `EvidencePacket.to_prompt_text()` ([evidence_packet.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/generation/evidence_packet.py)) and filename/extension-prioritized `attachment_page` retrieval ([pipeline.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/retrieval/pipeline.py)).
- Verified retrieval & live Gemini answers (verified synthetic data only; `6` bounded closure Gemini calls + `3` earlier = `9` total):
  - `"What error is shown in checkout-timeout-error.png attached to PAY-104?"` -> **`answered`**, citing `checkout-timeout-error.png` (page `1`): `CHECKOUT TIMEOUT 504`, `SANDBOX CREDENTIALS MISSING`, `RETRY BACKOFF REQUIRED`.
  - `"What requirements are mentioned in merchant-requirements.pdf?"` -> **`answered`**, citing `merchant-requirements.pdf` page `1` (`HMAC-SHA256 signatures`) and page `2` (`QA approval is required before Friday`).
  - `"What feedback did the client provide for PAY-104?"` -> **`answered`**, citing `client-feedback.docx` (page `1`, `docx_text`, SHA-256 `dd66d218...`) and Jira comment `10033` (`author_role: "client"`).
  - Retrieval checks also confirmed `staging-webhook-log.jpg` (page `1`), `client-feedback.docx` (page `1`), and ambiguous `"What error is shown in the attached screenshot?"` (`checkout-timeout-error.png` page `1`).

## 4. Known GitHub Limitations
- Direct Checks API (`/commits/{sha}/check-runs`) returns `403` (fine-grained PAT lacks `Checks: Read-only`); `.github/workflows/*` push returned `403` (`Workflows: Read and write` not granted).
- Posted commit statuses (`ci/sarathi-unit-tests`, `ci/sarathi-sandbox-gate`) and simulated deployments (`staging`, `production`) are **simulated pilot evidence**, not real CI execution or production deployment.

## 5. Final Regression Suite & Live DB State
- **Backend:** `ruff check . && pytest -q --tb=short` -> `All checks passed!`, **`71 passed, 1 warning in 155.04s`** (upstream Starlette `BlockingPortal` DeprecationWarning).
- **Teams bot:** `ruff check . && pytest -v` -> `All checks passed!`, **`13 passed, 7 warnings in 5.75s`**.
- **Frontend:** `eslint`, `tsc --noEmit`, `vite build` (`dist/assets/index-D4k6bzvQ.js 238.34 kB`), `vitest` -> **`4 passed`** across `2` test files.
- **Post-pytest read-only live sync (`sync_and_index_live`):** Re-populated `demo-payment` cleanly (`11` commits, `1` PR, `2` commit statuses, `2` deployments, `2` Jira comments, `7/7` extracted & indexed attachments, `0` duplicate jobs on re-sync).
