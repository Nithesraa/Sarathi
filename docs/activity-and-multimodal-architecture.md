# Sarathi — Activity & Multimodal Extension Architecture (Module 21)

## 1. Existing Capabilities Reused
- **Jira Comments & ADF (`backend/app/connectors/jira.py`, `backend/app/normalization/parsers.py`):** Already parses `description_adf` via `adf_to_text`, fetches paginated Jira comments, and emits `DeliveryEventInput(event_type="comment", ...)`. Module 23 extends this with `updated_at`, `visibility`/`jsdPublic`, client-role classification, `attachments` metadata, and safe ADF `media` extraction.
- **GitHub Read-Only Connector (`backend/app/connectors/github.py`):** Reuses `request_with_retry`, commit-SHA tracking, and `GitHubLiveConnector` allowlist boundaries. Module 22 adds read-only endpoints:
  - `GET /repos/{owner}/{repo}/commits` & `/commits/{ref}`
  - `GET /repos/{owner}/{repo}/pulls` & `/pulls/{pull_number}/files`
  - `GET /repos/{owner}/{repo}/actions/runs`
  - `GET /repos/{owner}/{repo}/commits/{ref}/check-runs`
  - `GET /repos/{owner}/{repo}/deployments` & `/deployments/{deployment_id}/statuses`
- **RAG Pipeline & Security:** Retains `BAAI/bge-small-en-v1.5` (384d ONNX), PostgreSQL + pgvector + FTS, RRF (`k=60`), MiniLM reranker, `EntityLink`, `DeliveryEpisode`, `EvidencePacket`, `validate_and_build_citations`, `validate_synthetic_provenance_for_gemini`, and `ENABLE`/`FORCE ROW LEVEL SECURITY`.

## 2. Proposed Additive Data Model (Modules 22–24)
- **Module 22:** `github_commits`, `github_pull_requests`, `github_workflow_runs`, `github_deployments` (all workspace-scoped with `ENABLE`/`FORCE ROW LEVEL SECURITY` and `sarathi_app` grants) + `source_records` (`source_type` / `record_subtype`) for chunking & citations.
- **Module 23:** `jira_comments` (preserving `visibility`, `jsd_public`, `author_role`: `client` vs `commenter`) and `jira_attachments` (`attachment_id`, `comment_id` nullable, `filename`, `mime_type`, `size_bytes`, `sha256`, `extraction_status`, `access_scope_key`).
- **Module 24:** `extracted_document_pages` / attachment chunks storing `page_number`, `section_heading`, `extraction_method`, `ocr_quality`, and `content_hash`.

## 3. Local Extraction & OCR Library Compatibility (Zero Installs in Module 21)
| Library / Tool | Purpose | License | Windows Status |
|---|---|---|---|
| `markdown-it-py` | Markdown AST parsing | MIT | Already installed |
| `pypdf` | Text-based PDF extraction | BSD-3-Clause | Pure Python; pending Module 24 approval |
| `pypdfium2` | Scanned PDF page rendering | Apache-2.0 / BSD | Prebuilt Windows wheel; pending approval |
| `Pillow` | Image handling | HPND (BSD-style) | Prebuilt Windows wheel; pending approval |
| `pytesseract` + Tesseract | Screenshot / scanned OCR | Apache-2.0 | Wrapper + native Windows binary; pending approval |
| `python-docx` | DOCX paragraphs & tables | MIT | Prebuilt `lxml` wheel; pending approval |
