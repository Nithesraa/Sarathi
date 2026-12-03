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

## Module 00 Sub-step Log

- [x] Read complete `Sarathi_RAG_Antigravity_Implementation_Plan_v4.md` specification
- [x] Persist mandatory execution protocol in `GEMINI.md`
- [x] Inspect OS, CPU, RAM, GPU, disk space, Python, Node.js, PostgreSQL/pgvector, container/WSL2 support, Ollama, and local ports
- [x] Run `conda-forge` dry-run for `postgresql=16` and `pgvector` (`postgresql-16.15` + `pgvector-0.8.6` on `win-64`)
- [x] Update specification, `PROGRESS.md`, and `docs/test-reports/module-00.md` for pluggable LLM architecture (`gemini` free tier primary for synthetic demo data; `ollama` optional & deferred)
- [x] Verify Gemini free-tier eligibility, quota structure, and data-privacy trade-offs
- [ ] Human approval of revised Module 00 strategy & `GREEN SIGNAL MODULE 00`
