# Module 01 — Foundation and Local Services Report

**Module:** `01 — Foundation and local services`  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Date:** `2026-12-03`  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo`  

---

## 1. Implemented Deliverables

1. **Isolated Environments & Database Setup (`D:\sarathi-cache\`):**
   - `D:\sarathi-cache\envs\sarathi-db`: `postgresql=16.15`, `pgvector=0.8.6` (`conda-forge`, `win-64`).
   - `D:\sarathi-cache\envs\sarathi-rag`: `python=3.11.18` with pinned backend packages (`backend/requirements.txt`, `backend/requirements.lock.txt`).
   - `D:\sarathi-cache\pgdata`: Initialized with conservative 8 GB RAM settings (`shared_buffers=128MB`, `work_mem=4MB`, `maintenance_work_mem=64MB`, `effective_cache_size=512MB`, `max_connections=25`, `listen_addresses='127.0.0.1'`).
   - Roles & extension (`infra/postgres/init_roles_and_ext.sql`): `postgres_admin` (one-time admin only), `sarathi_owner` (DB/schema owner, non-superuser, no `BYPASSRLS`), `sarathi_app` (restricted runtime role, non-superuser, non-owner, no `BYPASSRLS`), and `CREATE EXTENSION vector` (`0.8.6`).
2. **Git Repository & Configuration:**
   - Initialized local Git repository (`git init`) with `.gitignore` excluding `.env`, `pgdata/`, `.conda/`, `node_modules/`, caches, and logs.
   - Created `.env.example` and local `.env` (gitignored; `postgres_admin` excluded; `GEMINI_API_KEY` read from backend environment only).
3. **FastAPI Backend (`backend/`):**
   - `backend/app/config.py`: Validates loopback host, rejects `postgres_admin` / `sarathi_owner` in runtime `DATABASE_URL`, enforces synthetic-only guard (`APP_MODE=fixture` and `ALLOW_LIVE_CONNECTORS=false`) when `LLM_PROVIDER=gemini`, and protects `GEMINI_API_KEY` with `SecretStr`.
   - `backend/app/db.py`: Verifies PostgreSQL connectivity, `vector` extension (`0.8.6`), and `sarathi_app` restricted role privileges.
   - `backend/app/llm_health.py`: Pluggable LLM provider readiness (`gemini` free-tier config + synthetic-only guard; `ollama` optional/deferred).
   - `backend/app/main.py`: Explicit localhost CORS (`http://127.0.0.1:5173`, `http://localhost:5173`), `GET /health/live`, and `GET /health/ready`.
4. **React + TypeScript + Vite Frontend (`frontend/`):**
   - Enterprise readiness shell (`frontend/src/App.tsx`, `frontend/src/api/health.ts`) displaying live backend `/health/ready` status for PostgreSQL + pgvector and the pluggable LLM provider, plus honest error handling when backend is offline.
5. **Local Startup Scripts:**
   - `infra/postgres/start_postgres.ps1`, `infra/postgres/stop_postgres.ps1`, `scripts/start_local.ps1`, `scripts/stop_local.ps1`.

---

## 2. Verification & Test Results

| Check | Command | Exit Code | Result |
|---|---|---|---|
| **PostgreSQL + pgvector init, cosine search, restart persistence, role isolation** | `init_roles_and_ext.sql` + `psql` smoke + `stop_postgres.ps1` / `start_postgres.ps1` | `0` | `CREATE EXTENSION vector` (`0.8.6`); synthetic cosine distances `0.0000`, `0.2000`, `1.0000`; `3` rows persisted across restart; `sarathi_app` (`f/f/f/f`) verified |
| **Backend unit & integration tests** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m pytest -q -v` (in `backend/`) | `0` | **8 passed, 0 failed, 0 skipped** (7 unit + 1 real PostgreSQL integration test) |
| **Backend lint** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m ruff check .` (in `backend/`) | `0` | `All checks passed!` |
| **Frontend lint** | `npm run lint` (in `frontend/`) | `0` | Passed (0 errors) |
| **Frontend typecheck** | `npm run typecheck` (in `frontend/`) | `0` | Passed (`tsc --noEmit`) |
| **Frontend unit tests** | `npm run test` (`vitest run` in `frontend/`) | `0` | **2 passed, 0 failed** (`tests/App.test.tsx`) |
| **Frontend production build** | `npm run build` (`tsc -b && vite build` in `frontend/`) | `0` | Built `dist/` in `2.22s` (`1578 modules transformed`) |
| **Live local service smoke** | `uvicorn` (`127.0.0.1:8000`) + `vite` (`127.0.0.1:5173`) + `Invoke-RestMethod` | `0` | `/health/live` -> `{"status":"alive","mode":"fixture"}`; `/health/ready` -> HTTP 200 (`status: "ready"`, `pgvector_version: "0.8.6"`, `runtime_role: "sarathi_app"`); frontend -> HTTP 200 |
| **Gitignore check** | `git status -s` | `0` | `.env`, `pgdata`, `node_modules`, and caches excluded |

---

## 3. Observed Memory Footprint (Live Services)

Measured while PostgreSQL, FastAPI (`uvicorn`), and Vite (`node`) were running concurrently:
- **PostgreSQL 16.15 (7 processes):** ~`90.4 MB` total WorkingSet
- **FastAPI (`uvicorn`):** ~`55.7 MB` WorkingSet
- **Vite dev server (`node`):** ~`143.0 MB` WorkingSet
- **System Free RAM:** `0.73 GB` free of `7.69 GB` total

---

## 4. Known Limitations & Remaining Scope

- **Ollama:** Intentionally deferred (not installed; no local LLM pulled).
- **Gemini live API call:** Not executed in Module 01 (deferred to Module 08 per specification; Module 01 verifies backend config, `SecretStr` masking, and synthetic-only guard). Note: `GEMINI_API_KEY` was detected in the process environment during testing and remained masked.
- **Browser UI visual inspection:** Verified HTTP 200 serving and Vitest DOM component tests; full Playwright browser E2E testing is scheduled in Module 09.

---

## 5. Gate Status

- **Status:** `PASSED — AWAITING HUMAN APPROVAL`
- **Next Module (not started):** `Module 02 — Canonical records, PostgreSQL schema, demo auth, RLS`
- **Approval Required:** **`GREEN SIGNAL MODULE 01`**
