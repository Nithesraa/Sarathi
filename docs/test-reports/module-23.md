# Module 23 Test Report — Jira Client Comments and Attachment Ingestion

**Status:** `APPROVED (LOCAL)`
**Date:** 2026-12-18
**Branch:** `feature/sarathi-teams-production`

## 1. Implementation Summary
- **Migration `0007_jira_attachments` ([0007_jira_comments_and_attachments.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/migrations/versions/0007_jira_comments_and_attachments.py)):** Added `jira_comments` and `jira_attachments` tables with `ENABLE` & `FORCE ROW LEVEL SECURITY` (`app.workspace_id` + `app.scope_keys`) and `sarathi_app` grants.
- **ORM Models ([models.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/storage/models.py)):** Added `JiraComment` and `JiraAttachment` models.
- **Jira Comments & Attachment Connector ([jira_attachments.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/connectors/jira_attachments.py)):**
  - Implemented `fetch_paginated_jira_comments` (`/rest/api/3/issue/{issue_key}/comment`) reusing `adf_to_text`.
  - Implemented `classify_comment_author_role` (`"client"` only when `author_account_id` is in verified `client_account_ids`; otherwise `"commenter"`).
  - Implemented `adf_extract_media_refs` without assuming ADF media IDs equal Jira attachment IDs.
  - Implemented `download_jira_attachment` with strict HTTPS allowlisted origins, `follow_redirects=False` with `Authorization` stripping on cross-host allowlisted redirects, 5 MB safety size limit, MIME + magic-byte signature validation, SHA-256 deduplication, and atomic temp-file writes under workspace-isolated cache storage.
  - Implemented `persist_jira_comments_and_attachments` with verified comment-to-attachment associations (`att-2002` remains issue-level `comment_id=None`), unsupported MIME marking (`.doc` -> `"unsupported"`), deleted comment/attachment reconciliation (`is_deleted=True`), and durable per-attachment `extract_attachment` `IndexJob` queuing.
- **Synthetic Fixtures ([comments_and_attachments.json](file:///d:/Pearl_Thoughts/sarathi-rag-demo/fixtures/jira/demo-payment/comments_and_attachments.json)):** Added synthetic PAY-104 client comment (`10001`), internal engineering comment (`10002`), unmapped guest comment (`10003`), PNG (`att-2001`), PDF (`att-2002`), and unsupported `.doc` (`att-2003`).
- **Deferred:** OCR and document extraction package installation (`pypdf`, `pypdfium2`, `Pillow`, `pytesseract`, `python-docx`, `Tesseract`) remains deferred to Module 24. Live Jira issues were not modified.

## 2. Executed Commands & Results
- **Alembic migration:** `D:\sarathi-cache\envs\sarathi-rag\python.exe -m alembic upgrade head` (`0006_github_activity -> 0007_jira_attachments`) -> `exit 0`
- **Backend lint:** `D:\sarathi-cache\envs\sarathi-rag\python.exe -m ruff check .` -> `All checks passed!`
- **Module 23 tests ([test_jira_comments_and_attachments.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/tests/test_jira_comments_and_attachments.py)):** `3 passed, 1 warning in 4.09s`
  - `test_jira_comment_pagination_classification_and_media_refs`: 2-page comment pagination via `httpx.MockTransport`, `client` vs `commenter` classification, ADF `media` ref extraction.
  - `test_secure_attachment_download_controls`: cross-host allowlisted redirect strips `Authorization`, valid PNG & PDF SHA-256 + magic-byte checks, rejection of untrusted origin, untrusted redirect, oversized payload, and MIME/magic-byte mismatch.
  - `test_persist_jira_comments_attachments_reconciliation_jobs_and_rls`: fixture persistence, idempotent `extract_attachment` job queuing (`2` jobs for `att-2001` and `att-2002`; `att-2003` `.doc` marked `unsupported`), unassociated `att-2002` `comment_id is None`, cross-workspace RLS isolation (`demo-restricted` sees `0` rows), and deleted comment/attachment reconciliation (`reconciled_deleted == 2`).
- **Full backend regression suite:** `D:\sarathi-cache\envs\sarathi-rag\python.exe -m pytest -q --tb=short` -> **`67 passed, 1 warning in 84.63s`** (upstream Starlette `BlockingPortal` DeprecationWarning).
