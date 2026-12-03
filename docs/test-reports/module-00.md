# Module 00 — Preflight and Architecture Review Report (Revised)

**Module:** `00 — Preflight and architecture review`  
**Status:** `BLOCKED` (Architecture revised for pluggable Gemini free-tier / deferred Ollama strategy; awaiting human re-approval and `GREEN SIGNAL MODULE 00`)  
**Date:** `2026-12-03`  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo`  

---

## 1. Environment Inspection Results

All hardware/software checks were executed read-only via PowerShell.

| Component | Observed Value | Status / Notes |
|---|---|---|
| **OS** | Microsoft Windows 11 Home Single Language `10.0.26300` (64-bit) | Supported |
| **CPU** | 13th Gen Intel(R) Core(TM) i5-1335U (10 cores, 12 logical processors) | CPU-only local embeddings & reranking |
| **RAM** | **7.69 GB** total physical memory (`0.69 GB` free during inspection) | **Critical constraint** — Profile C Ultra Lite + pluggable LLM |
| **GPU / VRAM** | Intel(R) Iris(R) Xe Graphics (integrated, ~2 GB shared AdapterRAM); `nvidia-smi` not found | No CUDA / discrete GPU |
| **Disk Space** | `C:` `90.58 GB` free; `D:` `462.82 GB` free | Store envs, DB data, and caches on `D:` |
| **Git** | `git version 2.50.1.windows.1` | Repo initialization planned for Module 01 |
| **Python** | `Python 3.13.5` (system); `conda` available | Isolated Python 3.11 env (`D:\sarathi-cache\envs\sarathi-rag`) |
| **Node.js / npm** | `node v22.16.0`, `npm 11.6.1` | Ready for React + TypeScript + Vite |
| **PostgreSQL + pgvector** | `conda-forge` dry-run resolved `postgresql-16.15` + `pgvector-0.8.6` (`win-64`) | Feasibility verified; `sarathi-db` env & `pgdata` initialized on `D:`, server stopped |
| **Ollama** | Not installed (installation cancelled/deferred) | **Deferred** until local private-data inference is required & approved |
| **Local Ports** | `5173`, `8000`, `5432`, `11434` all `AVAILABLE` | No port conflicts |

---

## 2. Revised Architectural Decisions (Profile C Ultra Lite + Pluggable LLM)

The complete RAG architecture from `Sarathi_RAG_Antigravity_Implementation_Plan_v4.md` is retained across all 12 modules.

### Pluggable LLM Deployment Strategy
- **Configurable via environment variables:** `LLM_PROVIDER` (`gemini` or `ollama`) and `LLM_MODEL`.
- **1. Primary Provider for Synthetic Demo Data — Gemini API Free Tier (`LLM_PROVIDER=gemini`):**
  - Recommended model: `gemini-2.5-flash-lite` (or `gemini-2.5-flash`).
  - **Free-Tier Eligibility & Quota Verification:**
    - Google AI Studio Free Tier (with **no Cloud Billing account linked**) provides free-tier access per project.
    - `gemini-2.5-flash-lite`: ~10–15 RPM, 250,000 TPM, ~20–500 RPD (dynamic by Google rollout/project).
    - `gemini-2.5-flash`: ~5–10 RPM, 250,000 TPM, ~20–250 RPD (dynamic).
    - *Action required before Module 08:* User creates a Google AI Studio API key with **no billing account linked** and verifies the exact live RPM/RPD quota in Google AI Studio (`aistudio.google.com/rate-limit`).
  - **Mandatory Security & Privacy Guardrails:**
    - `GEMINI_API_KEY` stored **exclusively** in backend `.env` (never exposed to frontend, logs, or Git).
    - **Hard synthetic-only guard:** Gemini free-tier inputs/outputs may be reviewed/used by Google per free-tier terms. Therefore, the backend **must block** any confidential, live, or non-synthetic data from being sent to `gemini` (fail closed unless `APP_MODE=fixture` and all evidence is synthetic).
    - No paid billing enabled; no automatic fallback to paid tiers; `429` quota errors surface honestly.
- **2. Optional Local Provider for Private Data — Ollama (`LLM_PROVIDER=ollama`):**
  - Target model: `qwen3:1.7b` (`LLM_CONTEXT_TOKENS=2048`, thinking mode disabled where supported).
  - **Deferred:** Ollama installation and model download will not run in Module 01 unless explicitly requested and approved later.

### Retrieval, Embedding & Scope Configuration
| Setting | Approved Value |
|---|---|
| **Dense Embedding Model** | `BAAI/bge-small-en-v1.5` (384 dimensions, local CPU, MIT) |
| **Embedding Table** | `chunk_embeddings_bge_small_en_v15_384` |
| **Reranker** | `cross-encoder/ms-marco-MiniLM-L-6-v2` (`RERANKER_MAX_LENGTH=512`, `RERANK_TOP_N=10`, local CPU, Apache-2.0) |
| **Retrieval Top-K** | `DENSE_TOP_K=20`, `LEXICAL_TOP_K=20`, `EVIDENCE_TOP_K=3–5` (+ mandatory linked evidence) |
| **Storage & Caches** | `D:\sarathi-cache\envs\`, `D:\sarathi-cache\pgdata`, `D:\sarathi-cache\huggingface` |
| **Project Scope** | `D:\Pearl_Thoughts\sarathi-rag-demo` (new Git repo); synthetic fixtures first; `github.com` & Jira Cloud provisional defaults (configurable base URLs) |
| **Evaluation Scope** | Reduced 20-question evaluation dataset; all mandatory security, isolation, citation, and regression tests retained |

---

## 3. PostgreSQL + pgvector Feasibility Check (`conda-forge`)

- **Dry-run command:** `conda create -n sarathi-db --override-channels -c conda-forge postgresql=16 pgvector --dry-run` -> **Exit code 0**.
- **Resolved packages (`win-64`):** `postgresql-16.15` (19.9 MB), `pgvector-0.8.6` (148 KB), `libpq-16.15` (3.5 MB), plus 12 runtime libraries (total 36.4 MB). Zero unofficial DLLs, WSL2, or Docker required.

---

## 4. Current Workspace State & Module 01 Plan

- **Already prepared on disk (from brief initial Module 01 window before strategy revision):**
  - `D:\sarathi-cache\envs\sarathi-db` (`postgresql=16.15`, `pgvector=0.8.6`)
  - `D:\sarathi-cache\envs\sarathi-rag` (`python=3.11`)
  - `D:\sarathi-cache\pgdata` (cluster initialized with conservative 8 GB RAM settings; PostgreSQL is currently **stopped**)
  - `.gitignore` and `infra/postgres/` (`init_roles_and_ext.sql`, `start_postgres.ps1`, `stop_postgres.ps1`)
  - Ollama installation was cancelled and deferred.
- **Remaining for Module 01 (after `GREEN SIGNAL MODULE 00`):**
  1. Start PostgreSQL, run `init_roles_and_ext.sql` (`postgres_admin` one-time setup), verify `CREATE EXTENSION vector`, synthetic cosine search, restart persistence, and `sarathi_owner` / `sarathi_app` role isolation.
  2. Initialize Git repo (`D:\Pearl_Thoughts\sarathi-rag-demo`).
  3. Install pinned backend Python dependencies in `sarathi-rag`, scaffold FastAPI backend with pluggable `LLM_PROVIDER` config validation (`gemini` primary / `ollama` optional without requiring Ollama to be installed when `LLM_PROVIDER=gemini`), health routes (`/health/live`, `/health/ready`), and CORS.
  4. Scaffold React + TypeScript + Vite frontend shell.
  5. Run all Module 01 tests (`pytest`, `ruff`, `eslint`, `tsc`, `vitest`, `vite build`) and live health verification, then update `PROGRESS.md` and `docs/test-reports/module-01.md`.

---

## 5. Gate Status

- **Status:** `BLOCKED` (awaiting human re-approval of the revised pluggable LLM strategy and **`GREEN SIGNAL MODULE 00`**).
