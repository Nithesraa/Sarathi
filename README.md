# Sarathi RAG Demo

> **Demonstration Notice:** This repository is a **functional Retrieval-Augmented Generation (RAG) demonstration using synthetic fixtures** (`demo-payment` and `demo-restricted` workspaces). It is not a production-validated enterprise deployment, does not connect to live company tenants by default, and performs zero automatic external writebacks.

## Overview & Problem Statement

Engineering leaders and delivery teams often face fragmented status across **GitHub** (release policies and QA gates), **Microsoft Teams** (standup commitments and blockers), and **Jira** (ticket state, dependencies, and changelogs). A Jira ticket marked `In Progress` can still be at risk for a Friday release due to an unfulfilled GitHub QA requirement or a Teams blocker.

**Sarathi** solves this by unifying all three sources into a single **PostgreSQL + pgvector** database with source-aware hierarchical chunking, hybrid retrieval (dense vector + PostgreSQL full-text search + Reciprocal Rank Fusion), cross-encoder reranking, deterministic delivery episodes, and citation-validated LLM synthesis.

## Key Features

- **Three-Source Ingestion + Live Activity & Multimodal Evidence:** GitHub Markdown, commits, pull requests, Actions workflow runs, commit statuses, and simulated deployment records; Microsoft Teams JSON conversations (plus credential-ready Graph connector); and Jira JSON issues, client comments, and multimodal attachments (`TXT`, `MD`, `PNG`, `JPG`, `PDF`, scanned PDF, `DOCX`, `CSV`) with local Tesseract OCR + `pypdf`/`pypdfium2`/`python-docx` extraction, deterministic IDs, revision history, and tombstones.
- **Source-Aware Hierarchical Chunking:** Markdown AST + recursive splits, Teams conversation/thread/time windows, Jira issue/field/event chunks, dual-tokenizer budgets, and contextual prefixes.
- **Local CPU ONNX Inference (8 GB RAM Profile C Ultra Lite):** `BAAI/bge-small-en-v1.5` (384d normalized embeddings) + `cross-encoder/ms-marco-MiniLM-L-6-v2` reranker via ONNX Runtime.
- **Hybrid Retrieval & Exact SQL Bypass:** Exact `PAY-104` status/assignee lookups bypass embeddings & LLM (`1.89–3.06 ms`); semantic/cross-source queries fuse pgvector exact cosine + PostgreSQL FTS (`ts_rank_cd`) via RRF (`k=60`) and cross-encoder reranking.
- **Delivery Episodes:** Deterministic issue-centric synthesis separating recorded facts from inferred delivery risks and advisory human actions.
- **Pluggable LLM & Synthetic-Only Guard:** `gemini-3.5-flash-lite` free tier for synthetic demo data (`ollama` optional/deferred for private data), with a fail-closed provenance guard blocking confidential, live, mixed, or unknown-provenance data (`0` outbound calls).
- **Row-Level Security & Citation Integrity:** Forced PostgreSQL RLS under restricted `sarathi_app` role, mid-generation/poll ACL & revision rechecks, and strict `E#` citation validation.

## Technology Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite 6, Tailwind CSS v4, Lucide React |
| Backend | Python 3.11, FastAPI, Uvicorn, Pydantic v2 |
| Database | PostgreSQL 16.15 + pgvector 0.8.6, SQLAlchemy 2, Psycopg 3, Alembic |
| Embeddings & Reranking | `BAAI/bge-small-en-v1.5` (384d) + `cross-encoder/ms-marco-MiniLM-L-6-v2` via ONNX Runtime |
| LLM Provider | Pluggable `LLMProvider`: `gemini-3.5-flash-lite` (free tier, synthetic-only) / optional Ollama |
| Testing & Lint | `pytest`, `ruff`, `eslint`, `tsc`, `vitest`, Playwright |

## System Requirements & Project Structure

- **OS / Hardware:** Windows 11, 8 GB RAM (Profile C Ultra Lite), CPU-only.
- **Caches & Envs on `D:`:** `D:\sarathi-cache\envs\sarathi-rag` (Python 3.11), `D:\sarathi-cache\envs\sarathi-db` (PostgreSQL 16.15 + pgvector), `D:\sarathi-cache\pgdata`, `D:\sarathi-cache\huggingface`, `D:\sarathi-cache\ms-playwright`.

```text
sarathi-rag-demo/
├── backend/              # FastAPI app, chunking, embeddings, retrieval, delivery, generation, tests
├── frontend/             # React + TypeScript + Vite SPA, Vitest, Playwright E2E
├── infra/postgres/       # Windows PowerShell PostgreSQL start/stop/init scripts
├── scripts/              # demo_start.ps1, start_local.ps1, stop_local.ps1, warmup.ps1
├── evaluation/           # Frozen 20-question dataset & JSON evaluation artifacts
└── docs/                 # Architecture, API contract, demo script, Q&A, evaluation & test reports
```

## Configuration & Setup

1. Copy `.env.example` to `.env` and set local `sarathi_app` / `sarathi_owner` database URLs and your free-tier `GEMINI_API_KEY` (never commit `.env`).
2. Run Alembic migrations as `sarathi_owner`:
   ```powershell
   cd D:\Pearl_Thoughts\sarathi-rag-demo\backend
   & "D:\sarathi-cache\envs\sarathi-rag\python.exe" -m alembic upgrade head
   ```
3. Install frontend dependencies (if not already installed):
   ```powershell
   cd D:\Pearl_Thoughts\sarathi-rag-demo\frontend
   npm install
   ```

## Startup, Warm-Up & Shutdown

- **Primary One-Command Demo Startup (idempotent, localhost-only):**
  ```powershell
  cd D:\Pearl_Thoughts\sarathi-rag-demo
  .\scripts\demo_start.ps1
  ```
- **Model Warm-Up Only:** `.\scripts\warmup.ps1`
- **Safe Shutdown:** `.\scripts\stop_local.ps1`
- **Local URLs:**
  - Frontend UI: `http://127.0.0.1:5173`
  - Backend API Docs: `http://127.0.0.1:8000/docs`
  - Readiness Probe: `http://127.0.0.1:8000/health/ready`

## Synthetic Dataset & Supported Questions

- **Workspaces:** `demo-payment` (`Demo Analyst`, `payment-reader`) and `demo-restricted` (`Restricted Security Reader`, `security-reader`).
- **Fixtures & Live Synthetic Pilot:** `demo-payment` (`11` GitHub commits, `1` PR, `2` simulated commit statuses, `2` simulated deployments [`staging: success`, `production: failure`], `7` GitHub docs, `3` Teams conversations, `9` Jira issues `PAY-1`–`PAY-9` mapped to `PAY-104`–`PAY-112`, `2` Jira comments, and `7` extracted/indexed attachments) and isolated `demo-restricted` (`SEC-201`).
- **Example Questions:**
  - *"What changes were committed for PAY-104?"* (GitHub commits)
  - *"Has PAY-104 been deployed to production?"* (Simulated deployment status)
  - *"What error is shown in checkout-timeout-error.png attached to PAY-104?"* (Jira OCR attachment)
  - *"Why is PAY-104's Friday release at risk?"* (Cross-source)
  - *"Is PAY-104 ready for production release?"* (Cross-source)
  - *"What is the current status of PAY-104?"* (Exact SQL lookup bypassing Gemini)
  - *"Who approved the production release for PAY-104?"* (Abstention check)

## Application Screenshots

- [Overview Dashboard](docs/test-reports/screenshots/01-overview.png)
- [Ask Sarathi (Cross-Source Answer)](docs/test-reports/screenshots/02-ask-sarathi-cross-source.png)
- [Chunk Explorer](docs/test-reports/screenshots/03-chunk-explorer.png)
- [Retrieval Inspector](docs/test-reports/screenshots/04-retrieval-inspector.png)
- [Delivery Episodes](docs/test-reports/screenshots/05-delivery-episodes.png)
- [Evidence Drawer](docs/test-reports/screenshots/06-evidence-drawer.png)
- [Mobile Layout](docs/test-reports/screenshots/07-mobile-layout.png)

## Evaluation Summary (Frozen 20-Question Set)

| Metric | Measured Result |
|---|---|
| Initial Candidate Recall@20 (`dense`, `lexical`, `hybrid_rrf`) | `100.0%` |
| Final Evidence Recall@5 (`hybrid_rrf_rerank`) | `93.75%` |
| Complete Cross-Source Coverage (`hybrid_rrf_rerank`) | `80.0%` (4/5) |
| Exact Structured Lookups (`EV-JR-01`, `EV-JR-02`) | `100.0%` (2/2) |
| Citation Integrity & Factual Citation Support | `100.0%` (`20/20` answers, `36/36` material claims) |
| Answer Correctness (Manual Rubric) | `94.4%` (`17/18` answerable) |
| Unanswerable / Security Abstention | `100.0%` (`2/2`) |
| Warm End-to-End Latency (p50 / p95) | `1.70 s` / `5.13 s` |

See [docs/evaluation-report.md](docs/evaluation-report.md) for the initial 20-question baseline and [docs/activity-multimodal-evaluation-report.md](docs/activity-multimodal-evaluation-report.md) for the Module 26A 50-question activity & multimodal evaluation (`Recall@5 = 0.9211`, `MRR = 0.8816`, `nDCG@5 = 0.8725`, `12/12` safety/abstention/security checks, `0.0` unauthorized retrieval rate, `611.44 MB` peak process-tree memory).

## Security, Limitations & Troubleshooting

- **Security:** Forced PostgreSQL RLS, non-owner `sarathi_app` role, synthetic-only provenance guard (`0` outbound Gemini calls on confidential/unknown inputs), XSS-safe React rendering, and backend-only `GEMINI_API_KEY`.
- **Limitations:** Synthetic fixtures only (`live_unverified` connectors); single-turn Q&A by default; Gemini free-tier 15 RPM rate limit; multi-hop unmentioned Jira dependencies (`EV-CS-02`) require explicit key or graph expansion.
- **Troubleshooting:** If `/health/ready` returns degraded, ensure PostgreSQL is running on `127.0.0.1:5432`. If Gemini returns `quota_exhausted`, wait ~60s for the free-tier RPM window to reset.

## Production Deployment & Handover (Module 20)
- **Final Project Handover:** [docs/final-project-handover.md](./docs/final-project-handover.md)
- **Deployment Guide & Templates:** [docs/production-deployment-guide.md](./docs/production-deployment-guide.md) & `deploy/env/*.env.example`
- **Company Onboarding Checklist:** [docs/company-account-onboarding.md](./docs/company-account-onboarding.md)
- **Operations Runbook & Backup/Restore:** [docs/operations-runbook.md](./docs/operations-runbook.md), [docs/backup-and-restore-guide.md](./docs/backup-and-restore-guide.md)
- **Readiness Checklist:** [docs/production-readiness-checklist.md](./docs/production-readiness-checklist.md)
