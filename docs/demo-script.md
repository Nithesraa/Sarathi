# Sarathi RAG Demo — 5–8 Minute Company Demonstration Script

**Goal:** Demonstrate end-to-end grounded delivery intelligence across GitHub, Microsoft Teams, and Jira on an 8 GB RAM laptop.

---

## 1. Introduction & Problem (0:45)
- Start services with `.\scripts\demo_start.ps1` and open `http://127.0.0.1:5173`.
- Explain the problem: Jira says `PAY-104` is `In Progress`, but release risk lives across GitHub QA policies, Teams standup blockers, and dependent Jira tickets (`PAY-106`).
- Sign in as **Demo Analyst** (`demo-payment` workspace).

## 2. Overview & Data Sources (1:00)
- Show **Overview**: live counts (`6` GitHub docs, `3` Teams conversations, `9` Jira issues, `34` indexed chunks), `BAAI/bge-small-en-v1.5` (384d), `ms-marco-MiniLM-L-6-v2`, `gemini-3.5-flash-lite`, and PostgreSQL + pgvector readiness.
- Open **Data Sources**: show `fixture` mode badges (honest separation from `live_unverified`), click **Import All Fixtures** to show idempotent sync and job progress.

## 3. Chunk Explorer (1:00)
- Open **Chunk Explorer**, filter by `PAY-104`.
- Show **Side-by-side** view: `Original Source Text` vs `Contextually Enriched Embedding Text` (with source/repo/project/line prefixes), token counts, and parent-child IDs.

## 4. Exact SQL Bypass & Cross-Source Q&A (2:00)
- Open **Ask Sarathi**:
  1. Click **"Exact Jira lookup (bypasses LLM): PAY-104"** (`"What is the current status of PAY-104?"`) -> point out `Exact SQL Lookup (LLM bypassed)` badge (`~2–3 ms` lookup, zero LLM cost).
  2. Click **"Cross-source: PAY-104 Friday release risk"** -> show real-time pipeline stages (`Routing` → `Retrieving` → `Reranking` → `Generating` → `Validating` → `Completed`).
  3. Inspect the grounded answer: Recorded Facts (GitHub QA policy), Reported Statements (Teams blocker), Inferred Risks, and clickable `E1`–`E3` citations.
  4. Click `E1` to open the **Evidence Drawer** (shows author, timestamps, revision, hash, normalized excerpt, and `sarathi://evidence/...`).

## 5. Retrieval Inspector & Delivery Episodes (1:30)
- Click **Retrieval Inspector**: show `cross_source` route, stage timings, and the **Before-vs-After Candidate Ranking** table (`Dense Rank`, `Lexical Rank (PG FTS)`, `RRF Rank`, `Reranked Rank`, `Selected`).
- Open **Delivery Episodes**: inspect `PAY-104` showing Recorded Facts & Signals vs Inferred Risks & Proposed Human Actions (read-only, no auto-writebacks).

## 6. Abstention, Isolation & Evaluation Summary (1:00)
- Run **"Abstention check: Production approval"** -> returns `insufficient_evidence` without fabricating an approver.
- Sign out and sign in as **Restricted Security Reader** (`demo-restricted`) -> demonstrate PostgreSQL Row-Level Security isolates `SEC-201` completely from `demo-payment`.
- Close with measured evaluation metrics (`100%` initial Candidate Recall@20, `80%` cross-source coverage, `100%` citation integrity & support, `94.4%` answer correctness, `514 MB` peak RSS) and disclose synthetic-only scope.
