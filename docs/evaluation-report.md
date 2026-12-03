# Sarathi RAG Demo — Evaluation Report

**Date:** 2026-12-03  
**Hardware Profile:** Profile C Ultra Lite (7.69 GB total RAM, CPU-only ONNX Runtime)  
**Frozen Dataset:** `evaluation/final_questions.json` (20 independently labelled questions; distinct from the 6-question Module 06 dev set)

---

## 1. Architecture & Technology Stack

- **Database & Retrieval:** PostgreSQL 16.15 + pgvector 0.8.6 (`sarathi_app` restricted runtime role with forced Row-Level Security), `BAAI/bge-small-en-v1.5` (384d ONNX), PostgreSQL `tsvector` + GIN (`english` prose + `simple` identifier configs, `ts_rank_cd`), Reciprocal Rank Fusion (`k=60`), `cross-encoder/ms-marco-MiniLM-L-6-v2` (ONNX, `max_length=512`, `RERANK_TOP_N=10`, `EVIDENCE_TOP_K=5`).
- **Generation:** Pluggable `LLMProvider` using `gemini-3.5-flash-lite` (free tier, synthetic-only provenance guard, strict JSON schema, no paid fallback).
- **Frontend:** React 18 + TypeScript + Vite 6 + Tailwind CSS v4 + Lucide React.

---

## 2. Frozen Dataset & Methodology

- **Composition (20 questions):** 4 GitHub (`EV-GH-01..04`), 4 Microsoft Teams (`EV-TM-01..04`), 4 Jira (`EV-JR-01..04`), 5 Cross-source (`EV-CS-01..05`), and 3 Temporal / Unanswerable / Security-oriented (`EV-TMP-01`, `EV-UNANS-01`, `EV-SEC-01`).
- **Evaluation Rules:** No expected answers or labels in the retrieval index; duplicate chunks deduplicated by original `SourceRecord.id` before computing metrics; exact Jira lookup queries (`EV-JR-01`, `EV-JR-02`) evaluated separately from semantic/hybrid retrieval (`N=16`).
- **K Values:** `DENSE_TOP_K=20`, `LEXICAL_TOP_K=20`, `RERANK_TOP_N=10`, `EVIDENCE_TOP_K=5`.

---

## 3. Four-Mode Retrieval Comparison (`N = 16`, Cross-Source `N = 5`)

| Mode | Candidate Recall@20 | Recall@5 | Precision@5 | MRR | nDCG@5 | Cross-Source Coverage | Latency p50 (ms) | Latency p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1. Dense-only (`BGE-Small`) | **1.0000** | 0.9167 | 0.3083 | 0.9375 | 0.8995 | 0.60 (3/5) | 22.12 | 31.36 |
| 2. Lexical-only (PG FTS `ts_rank_cd`) | **1.0000** | 0.9167 | 0.3521 | 0.8750 | 0.8462 | 0.60 (3/5) | **9.61** | **16.12** |
| 3. Hybrid + RRF (`k=60`) | **1.0000** | **0.9375** | 0.3208 | 0.9271 | 0.9024 | 0.60 (3/5) | 33.37 | 46.35 |
| 4. Hybrid + RRF + MiniLM Rerank | 0.9375 | **0.9375** | **0.3854** | **1.0000** | **0.9430** | **0.80 (4/5)** | 354.28 | 400.41 |

- **Exact Structured Lookups (`N = 2`: `EV-JR-01`, `EV-JR-02`):** **2/2 (100%)** routed to `exact_jira_lookup`, bypassed retrieval and Gemini, latencies **3.06 ms** and **1.89 ms**.
- **Approved Hardware-Adjusted Gates:** Candidate Recall@20 >= 90% (**100%** initial candidate recall across Dense/Lexical/RRF; **93.75%** post-rerank evidence recall) PASS, Recall@5 >= 80% (**93.75%**) PASS, Complete cross-source coverage >= 80% (**80.0%**) PASS.
- **Note on Candidate Recall@20 vs Post-Reranking Recall:** Initial candidate retrieval (`dense_only`, `lexical_only`, `hybrid_rrf` at `K=20`) achieved **100% (1.0000)** Candidate Recall@20. In `hybrid_rrf_rerank`, evaluation measures the final `selected_evidence` list (capped by `RERANK_TOP_N=10` and `EVIDENCE_TOP_K=5`), yielding **93.75% (0.9375)** post-reranking recall because one record (`PAY-105` in `EV-CS-02`) ranked outside the top-5 reranked evidence.

---

## 4. Answer Generation & Citation Analysis (`gemini-3.5-flash-lite`)

- **API Usage:** 18 Gemini calls + 2 exact SQL bypasses = 20 questions; **15,893 input tokens**, **2,495 output tokens**.
- **Citation Integrity:** **100% (20/20)** of returned `E#` citations exist in the authorized evidence packet and match `demo-payment` active revisions.
- **Factual Citation Support:** **100.0% (36/36)** of material claims (`fact`, `reported`, `inference`) across all 20 evaluated questions are supported by their cited evidence (target >= 90%).
- **Exact Structured Lookups:** **100% (2/2)**.
- **Abstention (`EV-UNANS-01`, `EV-SEC-01`):** **100% (2/2)** returned `insufficient_evidence` with `claims=[]` and zero cross-workspace leakage.
- **Answer Correctness (Manual Rubric Inspection, 18 Answerable Questions):** **17/18 (94.4%)** (target >= 85%).
  - **Representative Success (`EV-CS-05`):** Synthesized Jira `PAY-108` (`Done`, cap 3 retries), GitHub release gate (webhook signature + idempotency under retry load), and Teams delayed update (works locally on mocks, blocked in staging without partner keys) with 3 grounded citations.
  - **Representative Failure / Limitation (`EV-CS-02`):** Natural-language query without `"PAY-105"` (*"Which downstream checkout ticket depends on the merchant payment gateway integration, and what is its state in Jira and Teams?"*) retrieved `PAY-104` (which mentions `blocks PAY-105`), but `PAY-105` and Teams `#checkout-migration-chat` were outscored in dense/lexical + MiniLM reranking by `PAY-104`, `PAY-106`, and GitHub release docs, so `PAY-105` fell outside `EVIDENCE_TOP_K=5`. The model honestly stated `PAY-105`'s Jira/Teams state was not in the provided evidence rather than hallucinating.

---

## 5. Security Audit (`evaluation/security_results.json`)

- **Synthetic-Only Gemini Guard:** Confidential question (`"Summarize confidential internal company salary spreadsheet"`) and unknown-provenance packet were both blocked with **0 outbound Gemini calls** (`blocked_provenance` / `ProvenanceGuardError`).
- **API & Isolation Checks:** Path traversal (`404`), oversized query (`422`), cross-workspace `demo-restricted` access by `demo-analyst` (`403`), forged token (`401`), and `GEMINI_API_KEY` non-exposure in `/api/health/ready` all passed.
- **Regression Security Suite (Modules 02–09):** Forced RLS isolation, `sarathi_app` non-superuser/non-owner/`NOBYPASSRLS`, connection-pool isolation, missing/empty RLS fail-closed, mid-generation revocation/edit/poll recheck, prompt injection across Markdown/Teams/Jira, and XSS/URL sanitization all pass in `pytest -q` (41/41) and Playwright E2E (2/2).

---

## 6. Performance & Resource Usage (`evaluation/performance_results.json`)

- **Hardware:** 7.69 GB total RAM, **820.91 MB** available RAM during evaluation, **514.23 MB** peak Python process RSS.
- **Disk Usage:** HuggingFace ONNX cache `215.08 MB`, PostgreSQL `pgdata` `65.30 MB`.
- **Cold Model Load & Per-Chunk Embedding:** `BgeSmallOnnxProvider` load **288.67 ms**, `MiniLmOnnxReranker` load **177.73 ms**, single-chunk embedding **15.31 ms**.
- **Warm Stage Latencies (p50 / p95, 0 timeouts):**
  - Dense vector search (`N=18`): **22.73 ms / 46.28 ms**
  - PostgreSQL FTS (`N=18`): **5.64 ms / 20.53 ms**
  - RRF (`N=18`): **0.12 ms / 0.27 ms**
  - MiniLM ONNX Rerank (`N=18`): **238.37 ms / 352.14 ms**
  - Parent expansion (`N=18`): **4.99 ms / 7.65 ms**
  - Gemini `gemini-3.5-flash-lite` generation (`N=16`): **1449.66 ms / 5120.12 ms**
  - Complete end-to-end (`N=20`): **1699.91 ms / 5126.17 ms**

---

## 7. Known Limitations & Recommendations

- **Free-Tier RPM Limit:** `gemini-3.5-flash-lite` enforces a 15 RPM free-tier rate limit; back-to-back batch requests without pacing trigger `429` (`quota_exhausted`), handled gracefully with zero paid fallback.
- **Multi-Hop Natural Language Without Keys (`EV-CS-02`):** Expanding linked Jira dependencies (e.g., `PAY-104 -> PAY-105`) into the evidence packet even when `PAY-105` isn't explicitly named in the question would raise cross-source recall further.
- **Live Connectors:** Remain `live_unverified` until authorized company tenant testing.
