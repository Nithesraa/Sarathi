# Sarathi — GitHub Delivery Activity & Jira Multimodal Evidence Extension Plan

**Baseline Branch:** `feature/sarathi-teams-production`
**Baseline Regression:** `79` passing automated tests (`62` backend + `13` Teams bot + `4` frontend)
**Hardware Profile:** Profile C Ultra Lite (Windows 11, Intel i5-1335U, ~8 GB RAM, CPU-only ONNX `BAAI/bge-small-en-v1.5` 384d + `cross-encoder/ms-marco-MiniLM-L-6-v2`)

## 1. Module Dependency Graph & Execution Protocol
- **Module 21 (Preflight & Architecture):** Complete before any schema or connector changes.
- **Module 22 (GitHub Delivery Activity Tracking):** Depends on Module 21. Additive migration (`0006`) + read-only GitHub REST APIs (commits, PRs, Actions runs, check runs, deployments/statuses) + event/PR/commit chunking.
- **Module 23 (Jira Client Comments & Attachment Ingestion):** Depends on Module 21. Additive migration (`0007`) + paginated Jira comments (`updated_at`, `visibility`, `jsdPublic`, client vs commenter classification) + attachment metadata + secure attachment downloads (allowlisted HTTPS origins, size/MIME/signature checks, SHA-256 dedup, unassociated attachments kept at issue level).
- **Module 24 (Local Document Extraction & OCR):** Depends on Module 23 (and explicit approval for `pypdf`, `pypdfium2`, `Pillow`, `pytesseract`, `python-docx`, and Tesseract binary). Sequential single-file/single-page processing with bounded memory/timeouts; macro/script execution prohibited.
- **Module 25 (Complete RAG, UI & Adaptive Card Integration):** Depends on Modules 22, 23, and 24. Exact structured routing for commit/deployment/issue queries, extended entity linking & delivery episodes, React UI + Evidence Drawer updates, Teams Adaptive Card updates, and reviewed synthetic allowlist additions.
- **Module 26 (Evaluation, Security & Manager Demo):** Depends on Module 25. Frozen multimodal/activity evaluation dataset, OCR & extraction accuracy metrics, full cross-stack + Playwright E2E regressions, and updated manager demo.

## 2. Acceptance Criteria Summary
- Zero breaking changes to existing `79`-test baseline, PostgreSQL RLS (`ENABLE`/`FORCE`), `sarathi_app` least-privilege role, or synthetic-only Gemini guard.
- Build/merge PR status is never conflated with production deployment status; missing deployment evidence is reported as `unknown` / `unverified`.
- Client vs internal/engineering comments are strictly distinguished; embedded ADF media IDs are never assumed equal to Jira attachment IDs.
- All attachments, comments, commit messages, and extracted OCR text remain untrusted data and are blocked from free-tier Gemini unless server-verified synthetic.
