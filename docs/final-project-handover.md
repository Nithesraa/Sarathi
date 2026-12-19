# Sarathi Final Project Handover

## 1. Implemented System Summary
Sarathi is an enterprise-ready delivery intelligence RAG platform integrating GitHub (Markdown docs, commits, PRs, Actions workflows, commit statuses, and deployments), Microsoft Teams (synthetic conversations + credential-ready Graph connector), and Jira (issues, comments, and multimodal attachments with local Tesseract OCR + PDF/DOCX/CSV/TXT/MD extraction) into a unified PostgreSQL 16 + pgvector 0.8.6 backend (`FastAPI`, Python 3.11), a Microsoft Teams bot (`microsoft-teams-apps==2.2.0`, Python 3.12), and a React + TypeScript + Tailwind CSS dashboard.

## 2. Key Architecture & Security Guarantees
- **Hybrid Retrieval:** Exact Jira SQL bypass (`< 10 ms` warm P50), `BAAI/bge-small-en-v1.5` (384d ONNX), PostgreSQL FTS (`ts_rank_cd`), RRF (`k=60`), `cross-encoder/ms-marco-MiniLM-L-6-v2` reranking, bounded `EntityLink` dependency expansion, and delivery episodes.
- **Security:** PostgreSQL `ENABLE` + `FORCE ROW LEVEL SECURITY`, `sarathi_app` least-privilege runtime role, signed Teams service HMAC + persistent PostgreSQL nonces/dedup, Entra RS256 JWKS + PKCE SPA, and strict synthetic-only Gemini provenance guard.
- **Reliability:** Durable PostgreSQL job queue (`SKIP LOCKED`, leases, fencing, exponential backoff), `DurableWorkerService`, `query_jobs` persistence, and checkpoint-safe incremental indexing.

## 3. Handover References
- Deployment: [production-deployment-guide.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/production-deployment-guide.md)
- Onboarding: [company-account-onboarding.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/company-account-onboarding.md)
- Operations: [operations-runbook.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/operations-runbook.md)
- Backup/Restore: [backup-and-restore-guide.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/backup-and-restore-guide.md)
- Readiness Checklist: [production-readiness-checklist.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/production-readiness-checklist.md)
- Evaluation: [comprehensive-evaluation-report.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/comprehensive-evaluation-report.md)
- Security: [production-security-assessment.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/production-security-assessment.md)
