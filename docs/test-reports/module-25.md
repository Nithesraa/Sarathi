# Module 25 Test Report — Complete RAG and Evidence Integration

**Status:** `APPROVED (LOCAL)`
**Date:** 2026-12-18
**Branch:** `feature/sarathi-teams-production`

## 1. Pre-Integration Audit & Migration
- **Additive Forward Migration `0009_rls_scope_enforcement` ([0009_rls_scope_enforcement.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/migrations/versions/0009_rls_scope_enforcement.py)):** Drops and recreates `sarathi_workspace_isolation` RLS policies on all `0006` + `0007` tables (`github_commits`, `github_pull_requests`, `github_workflow_runs`, `github_check_runs`, `github_deployments`, `jira_comments`, `jira_attachments`) to enforce both `app.workspace_id` and `access_scope_key = ANY(string_to_array(...))` even on databases previously migrated to original `0006`/`0007`.
- **Actual Process-Tree Memory (including Tesseract OCR subprocesses):** Measured `162.92 MB` peak working set across Python + Pillow + pypdf + pypdfium2 + Tesseract OCR (`checkout-timeout-error.png` + 2-page `merchant-requirements.pdf`).

## 2. Implementation Summary
- **Jira Comment & Attachment Chunking + Auto-Indexing ([jira_chunker.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/chunking/jira_chunker.py), [service.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/chunking/service.py), [extraction/service.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/extraction/service.py)):**
  - Added `chunk_jira_subrecord` for `jira_comment` and `jira_attachment_extracted` (preserving page numbers, extraction method, OCR confidence/uncertainty, comment association, attachment ID, filename, revision, and `is_synthetic` provenance).
  - Wired `auto_index=True` into `process_attachment_extraction_job` so successful `extract_attachment` jobs automatically run `chunk_workspace_records` + `index_workspace_chunks`.
- **Retrieval & Cross-Source Correlation ([pipeline.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/retrieval/pipeline.py), [router.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/retrieval/router.py), [linking.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/delivery/linking.py), [episodes.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/delivery/episodes.py)):**
  - Added targeted `github_commit` and `github_deployment` expansion in `run_authorized_retrieval` so build/Jira `Done` status is never confused with production deployment status.
  - Extended `linking.py` with SHA-based correlation (`commit/PR SHA -> workflow/check/deployment -> Jira issue`) and Jira comment/attachment linking.
  - Extended `episodes.py` with `commits`, `pull_requests`, `workflows`, `deployments`, `client_feedback`, `attachments`, `staging_deployment`, `production_deployment` (`Unverified` when absent), and `Done` vs non-`success` deployment conflict detection.
- **API & Frontend ([routes.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/api/routes.py), [OverviewScreen.tsx](file:///d:/Pearl_Thoughts/sarathi-rag-demo/frontend/src/screens/OverviewScreen.tsx), [ChunkExplorerScreen.tsx](file:///d:/Pearl_Thoughts/sarathi-rag-demo/frontend/src/screens/ChunkExplorerScreen.tsx), [DeliveryEpisodesScreen.tsx](file:///d:/Pearl_Thoughts/sarathi-rag-demo/frontend/src/screens/DeliveryEpisodesScreen.tsx), [EvidenceDrawer.tsx](file:///d:/Pearl_Thoughts/sarathi-rag-demo/frontend/src/components/EvidenceDrawer.tsx)):**
  - Added GitHub activity & Jira comment/attachment counts to `/overview`, subtype filtering (`github_commit`, `github_pr`, `github_workflow`, `github_deployment`, `comment`, `attachment_page`) to Chunk Explorer, deployment/feedback/attachment sections to Delivery Episodes, and full GitHub/Jira metadata (SHA, PR, workflow, deployment status, verified role, filename, page number, OCR confidence/uncertainty) to Evidence Drawer.
- **Teams Bot ([teams_response.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/teams-bot/app/formatters/teams_response.py), [teams_service.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/auth/teams_service.py)):**
  - Extended Adaptive Card citation formatting for commit SHAs, deployment environments/statuses, attachment filenames/pages, and comment roles; added the 10 Module 25 synthetic demonstration questions to `_CANONICAL_SUGGESTED_QUESTIONS` while preserving the synthetic-only Gemini guard.

## 3. Executed Regression & E2E Results
- **Alembic migration:** `alembic upgrade head` (`0008_attachment_extraction -> 0009_rls_scope_enforcement`) -> `exit 0`
- **Module 25 E2E & Security ([test_module25_complete_rag_integration.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/tests/test_module25_complete_rag_integration.py)):** Verified all 10 queries with deterministic fixtures & mocked LLM, `Done` vs `failure` conflict, same-workspace restricted-scope RLS (`default` scope sees `0` rows), and deletion invalidation.
- **Backend lint & full suite:** `ruff check . && pytest -q --tb=short` -> `All checks passed!`, **`71 passed, 1 warning in 96.47s`** (upstream Starlette `BlockingPortal` DeprecationWarning).
- **Teams bot lint & suite:** `ruff check . && pytest -v` -> `All checks passed!`, **`13 passed, 7 warnings in 9.85s`**.
- **Frontend lint, typecheck, build & tests:** `eslint`, `tsc --noEmit`, `vite build` (`dist/assets/index-D4k6bzvQ.js 238.34 kB`), `vitest` -> **`4 passed`** across `2` test files.
- **Pending:** Live GitHub deployment & live Jira attachment verification remain pending external token/permission updates (only synthetic fixtures & mocked LLM were used in Module 25).
