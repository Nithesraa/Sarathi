# Sarathi Production Deployment Guide

## 1. Architecture & Network Boundaries
- **PostgreSQL 16 + pgvector 0.8.6 (`5432`):** Internal network only (`sarathi_internal`), never exposed publicly.
- **RAG Backend (`FastAPI :8000`):** Internal network only, runs under `sarathi_app` (non-superuser, non-owner, no `BYPASSRLS`), non-root container user (`10001`).
- **Teams Bot (`microsoft-teams-apps==2.2.0 :3978`):** Exposed only via approved HTTPS reverse proxy / Azure Bot Service endpoint; authenticates to backend via signed HMAC-SHA256.
- **React Frontend (`:80` / `:5173`):** Served via HTTPS reverse proxy; uses Authorization Code + PKCE in `enterprise` mode.

## 2. Environment Templates
Use the separated templates in `deploy/env/` (placeholders only — never commit real `.env` files):
- [local-fixture.env.example](file:///d:/Pearl_Thoughts/sarathi-rag-demo/deploy/env/local-fixture.env.example)
- [live-pilot.env.example](file:///d:/Pearl_Thoughts/sarathi-rag-demo/deploy/env/live-pilot.env.example)
- [company-staging.env.example](file:///d:/Pearl_Thoughts/sarathi-rag-demo/deploy/env/company-staging.env.example)
- [company-production.env.example](file:///d:/Pearl_Thoughts/sarathi-rag-demo/deploy/env/company-production.env.example)

## 3. Container & Staging Artifacts (Static Configuration — Not Executed Locally)
- [backend/Dockerfile](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/Dockerfile)
- [teams-bot/Dockerfile](file:///d:/Pearl_Thoughts/sarathi-rag-demo/teams-bot/Dockerfile)
- [frontend/Dockerfile](file:///d:/Pearl_Thoughts/sarathi-rag-demo/frontend/Dockerfile)
- [deploy/docker-compose.staging.yml](file:///d:/Pearl_Thoughts/sarathi-rag-demo/deploy/docker-compose.staging.yml)
- [.github/workflows/ci.yml](file:///d:/Pearl_Thoughts/sarathi-rag-demo/.github/workflows/ci.yml)

## 4. Hosting & Sizing Estimates (Estimated — Not Measured Production Capacity)
- **Local Demo (verified):** 8 GB RAM, 4–10 vCPU, CPU-only ONNX + Tesseract OCR (`611.44 MB` peak process-tree memory including OCR subprocesses), ~5 GB disk for caches/DB.
- **Small Company Pilot (estimated):** 4 vCPU, 8–16 GB RAM, 30 GB SSD.
- **Production (estimated):** 8+ vCPU, 16–32 GB RAM, managed PostgreSQL 16 + pgvector, dedicated internal Ollama/enterprise LLM host if running local models.
