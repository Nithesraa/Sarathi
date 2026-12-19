# Sarathi RAG Demo — Implementation Progress

**Specification:** [Sarathi_RAG_Antigravity_Implementation_Plan_v4.md](./Sarathi_RAG_Antigravity_Implementation_Plan_v4.md)  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo` (Git repo initialization planned for Module 01)  
**Approved Hardware Profile:** **Profile C Ultra Lite** (pending re-approval of revised LLM strategy & `GREEN SIGNAL MODULE 00`)  
**PostgreSQL + pgvector Path:** `conda-forge` (`postgresql=16.15` + `pgvector=0.8.6` on `win-64`)  

## Revised Profile C Ultra Lite Configuration

- **Dense Embedding Model:** `BAAI/bge-small-en-v1.5` (384 dimensions, local CPU)
- **Reranker:** `cross-encoder/ms-marco-MiniLM-L-6-v2` (`RERANKER_MAX_LENGTH=512`, `RERANK_TOP_N=10`, local CPU)
- **Retrieval Top-K:** `DENSE_TOP_K=20`, `LEXICAL_TOP_K=20`, `EVIDENCE_TOP_K=3–5` (+ mandatory linked evidence when required)
- **Pluggable LLM Provider (`LLM_PROVIDER`, `LLM_MODEL` configurable via backend `.env`):**
  1. **Primary (synthetic demo data):** `gemini` — Gemini API free tier (e.g. `gemini-2.5-flash-lite` or `gemini-2.5-flash`, no linked billing account, `GEMINI_API_KEY` backend-only, hard guard blocking confidential/live data).
  2. **Optional local (private data):** `ollama` (`qwen3:1.7b`, `LLM_CONTEXT_TOKENS=2048`, thinking mode disabled where supported) — **installation and model pull deferred** until required and approved.
- **Execution Constraints:** CPU-only local embeddings/reranking, `concurrent_inference_jobs=1`, sequential model loading/unloading, pre-inference RAM check, caches on `D:` drive
- **Evaluation Scope:** Reduced 20-question evaluation dataset (all mandatory security, isolation, citation, and regression tests retained)
- **Connectors:** Synthetic fixtures initially; provisional adapter defaults `github.com` and Jira Cloud (base URLs configurable)

## Module Status

| Module | Name | Status | Report | Approved |
|---|---|---|---|---|
| 00 | Preflight and architecture review | `APPROVED` | [module-00.md](./docs/test-reports/module-00.md) | `GREEN SIGNAL MODULE 00` (2026-12-03) |
| 01 | Project foundation and local services | `APPROVED` | [module-01.md](./docs/test-reports/module-01.md) | `GREEN SIGNAL MODULE 01` (2026-12-03) |
| 02 | Canonical records, PostgreSQL schema, demo auth, RLS | `APPROVED` | [module-02.md](./docs/test-reports/module-02.md) | `GREEN SIGNAL MODULE 02` (2026-12-03) |
| 03 | Three ingestion adapters and fixtures | `APPROVED` | [module-03.md](./docs/test-reports/module-03.md) | `GREEN SIGNAL MODULE 03` (2026-12-03) |
| 04 | Source-aware chunking | `APPROVED` | [module-04.md](./docs/test-reports/module-04.md) | `GREEN SIGNAL MODULE 04` (2026-12-03) |
| 05 | Embeddings, pgvector storage and full-text indexing | `APPROVED` | [module-05.md](./docs/test-reports/module-05.md) | `GREEN SIGNAL MODULE 05` (2026-12-03) |
| 06 | Vector + full-text retrieval, RRF and reranking | `APPROVED` | [module-06.md](./docs/test-reports/module-06.md) | `GREEN SIGNAL MODULE 06` (2026-12-03) |
| 07 | Entity linking and delivery episodes | `APPROVED` | [module-07.md](./docs/test-reports/module-07.md) | `GREEN SIGNAL MODULE 07` (2026-12-03) |
| 08 | Pluggable LLM generation and backend integration | `APPROVED` | [module-08.md](./docs/test-reports/module-08.md) | `GREEN SIGNAL MODULE 08` (2026-12-03) |
| 09 | Frontend and browser integration | `APPROVED` | [module-09.md](./docs/test-reports/module-09.md) | `GREEN SIGNAL MODULE 09` (2026-12-03) |
| 10 | Evaluation, security and performance | `APPROVED` | [module-10.md](./docs/test-reports/module-10.md) | `GREEN SIGNAL MODULE 10` (2026-12-03) |
| 11 | Demo packaging and final acceptance | `PASSED — AWAITING HUMAN APPROVAL` | [module-11.md](./docs/test-reports/module-11.md) | Pending |
| 12 | Production and Teams integration preflight | `APPROVED` | [module-12.md](./docs/test-reports/module-12.md) | `GREEN SIGNAL MODULE 12` (2026-12-09) |
| 13 | Microsoft Teams bot foundation | `APPROVED` | [module-13.md](./docs/test-reports/module-13.md) | `GREEN SIGNAL MODULE 13` (2026-12-10) |
| 14 | Sarathi RAG backend integration | `APPROVED` | [module-14.md](./docs/test-reports/module-14.md) | `GREEN SIGNAL MODULE 14` (2026-12-10) |
| 15 | Teams app registration and packaging | `BLOCKED — ADMIN APPROVAL REQUIRED` | [module-15.md](./docs/test-reports/module-15.md) | Pending |
| 18A | Live Jira Cloud synthetic pilot integration | `APPROVED` | [module-18a.md](./docs/test-reports/module-18a.md) | `GREEN SIGNAL MODULE 18A` (2026-12-16) |
| 18B | Live GitHub synthetic pilot integration | `APPROVED` | [module-18b.md](./docs/test-reports/module-18b.md) | `GREEN SIGNAL MODULE 18B` (2026-12-16) |
| 18C | Microsoft Teams Graph data connector | `APPROVED (LOCAL) — LIVE VERIFICATION PENDING` | [module-18c.md](./docs/test-reports/module-18c.md) | `GREEN SIGNAL MODULE 18C (LOCAL)` (2026-12-16) |
| 17 | Enterprise identity and authorization | `APPROVED (LOCAL) — LIVE ENTRA VERIFICATION PENDING` | [module-17.md](./docs/test-reports/module-17.md) | `GREEN SIGNAL MODULE 17 (LOCAL)` (2026-12-16) |
| 19A | Automated synchronization and reliability | `APPROVED (LOCAL)` | [module-19a.md](./docs/test-reports/module-19a.md) | `GREEN SIGNAL MODULE 19A (LOCAL)` (2026-12-16) |
| 19B | RAG performance and retrieval optimization | `APPROVED (LOCAL)` | [module-19b.md](./docs/test-reports/module-19b.md) | `GREEN SIGNAL MODULE 19B (CONDITIONAL)` (2026-12-16) |
| 19C | Production security and comprehensive evaluation | `APPROVED (LOCAL)` | [module-19c.md](./docs/test-reports/module-19c.md) | `GREEN SIGNAL MODULE 19C (LOCAL)` (2026-12-16) |
| 20 | Production deployment preparation and company handover | `INDEPENDENT DEVELOPMENT COMPLETE — COMPANY INTEGRATION AND PRODUCTION ACCEPTANCE PENDING` | [module-20.md](./docs/test-reports/module-20.md) | `GREEN SIGNAL MODULE 20 (LOCAL)` (2026-12-16) |
| 21 | Activity & multimodal extension architecture and preflight | `APPROVED` | [module-21.md](./docs/test-reports/module-21.md) | `GREEN SIGNAL MODULE 21` (2026-12-18) |
| 22 | GitHub delivery activity tracking | `APPROVED (LOCAL) — LIVE ACTIVITY VERIFICATION PENDING` | [module-22.md](./docs/test-reports/module-22.md) | `GREEN SIGNAL MODULE 22 (LOCAL)` (2026-12-18) |
| 23 | Jira client comments and attachment ingestion | `APPROVED (LOCAL)` | [module-23.md](./docs/test-reports/module-23.md) | `GREEN SIGNAL MODULE 23 (LOCAL)` — `67 passed` (`test_jira_comments_and_attachments.py`: `3 passed`, same-workspace ACL verified) |
| 24 | Local document extraction and OCR | `APPROVED (LOCAL)` | [module-24.md](./docs/test-reports/module-24.md) | `GREEN SIGNAL MODULE 24 (LOCAL)` — `70 passed` (`test_document_extraction_and_ocr.py`: `3 passed`) |
| 25 | Complete RAG and evidence integration | `APPROVED (LOCAL)` | [module-25.md](./docs/test-reports/module-25.md) | `GREEN SIGNAL MODULE 25 (LOCAL)` — `71 passed` backend, `13 passed` teams-bot, `4 passed` frontend |
| 26A | Evaluation and security (GitHub activity + multimodal) | `APPROVED (LOCAL)` | [module-26a.md](./docs/test-reports/module-26a.md) | `GREEN SIGNAL MODULE 26A (LOCAL)` — 50-q `Recall@5=0.9211`, Safety `4/4` + `4/4` + `4/4`, `expanded_eval_60` `Recall@5=1.0` |
| 26B | Live synthetic source verification | `APPROVED` | [module-26b.md](./docs/test-reports/module-26b.md) | `GREEN SIGNAL MODULE 26B` — Live GH+Jira verified, SQL deployment lookup, 7/7 OCR/extraction, `71` backend + `13` bot + `4` frontend |
| 26C | Final manager demonstration & handover | `APPROVED` | [module-26c.md](./docs/test-reports/module-26c.md) | `GREEN SIGNAL MODULE 26C` (2026-12-19) — Independent development & live synthetic acceptance complete; `72` backend (`sarathi_test`), `13` bot, `4` frontend; 5 services running |

## Manager & Pilot Environment Notes (2026-12-10)

- **Teams Pilot Channel & Dev Tunnel Auth:** Manager confirmed using the existing PearlThoughts Microsoft Teams channel for Sarathi testing. `devtunnel.exe user show` verified `Logged in as Nithes@pearlthoughts.com using Microsoft.` (`C:\Users\ADMIN\AppData\Local\Microsoft\WinGet\Packages\Microsoft.devtunnel_Microsoft.Winget.Source_8wekyb3d8bbwe\devtunnel.exe`). Entra app registration remains `BLOCKED — ADMIN APPROVAL REQUIRED` (`AAD app: 403 Forbidden`); no public tunnel has been created or started.
- **Free Jira Cloud Setup (Manual Verification Complete — Integration Deferred to Module 18):**
  - `JIRA_BASE_URL=https://nithesraa006-1796886487744.atlassian.net`
  - `JIRA_PROJECT_KEY=PAY` | `JIRA_BOARD_ID=3`
  - Space: `Sarathi Payment Engineering` | Board type: `Kanban` | Subscription: `Free` (1 user, 0 work items)
  - Jira API authentication, automated synthetic issue population, and live Jira connector implementation are **deferred to Module 18**; existing fixture connector and all approved RAG strategies are preserved.

## Module 00 Sub-step Log

- [x] Read complete `Sarathi_RAG_Antigravity_Implementation_Plan_v4.md` specification
- [x] Persist mandatory execution protocol in `GEMINI.md`
- [x] Inspect OS, CPU, RAM, GPU, disk space, Python, Node.js, PostgreSQL/pgvector, container/WSL2 support, Ollama, and local ports
- [x] Run `conda-forge` dry-run for `postgresql=16` and `pgvector` (`postgresql-16.15` + `pgvector-0.8.6` on `win-64`)
- [x] Update specification, `PROGRESS.md`, and `docs/test-reports/module-00.md` for pluggable LLM architecture (`gemini` free tier primary for synthetic demo data; `ollama` optional & deferred)
- [x] Verify Gemini free-tier eligibility, quota structure, and data-privacy trade-offs
- [ ] Human approval of revised Module 00 strategy & `GREEN SIGNAL MODULE 00`
