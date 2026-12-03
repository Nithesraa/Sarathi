# Module 06 — Hybrid Retrieval, RRF and Cross-Encoder Reranking Report

**Module:** `06 — Vector + full-text retrieval, RRF and reranking`  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Date:** `2026-12-03`  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo`  

---

## 1. Implemented Deliverables

1. **Deterministic Query Router (`backend/app/retrieval/router.py`):**
   - Classifies `exact_jira_lookup` (bypasses embeddings, hybrid retrieval, and reranking), `temporal_delivery`, `cross_source`, `keyword`, and `semantic` intents.
2. **PostgreSQL FTS Query Builder (`backend/app/retrieval/lexical.py`):**
   - Extracts identifiers (`PAY-104`), quoted phrases (`(sandbox <-> credentials)`), and non-stopword sanitized keywords.
   - Strict `AND` query first, relaxing to `OR` when `< 3` candidates return; combines `english` + `simple` `tsvector`s + `entity_keys` overlap using `ts_rank_cd` (explicitly not BM25).
   - Safely handles stop-word-only questions and PostgreSQL operator characters.
3. **Reciprocal Rank Fusion (`backend/app/retrieval/rrf.py`):**
   - `RRF(d) = sum(1 / (60 + rank_i(d)))` with 1-based ranks, chunk ID deduplication, and deterministic tie-breaking.
4. **ONNX Runtime Cross-Encoder Reranker (`backend/app/retrieval/reranker.py`):**
   - `MiniLmOnnxReranker` running `cross-encoder/ms-marco-MiniLM-L-6-v2` (`onnx/model.onnx`, `86.8 MB`, pinned revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`, `max_length=512`, `batch_size=1`, CPU `onnxruntime==1.20.1`).
   - Enforces 64-token query budget and 512-token pair limit (no silent truncation), timeout fallback, and explicit `unload()` memory release.
5. **Authorized Retrieval & Parent Expansion Pipeline (`backend/app/retrieval/pipeline.py`):**
   - Dense Top-20 + Lexical Top-20 -> RRF -> Rerank Top-10 -> Top-5 + mandatory identifier evidence -> Authorized parent expansion + deduplication -> `RetrievalDiagnostics`.

---

## 2. Measured Performance, Memory & 4-Mode Development Evaluation

- **Model Downloads & Load Times:**
  - `BAAI/bge-small-en-v1.5` (`126.93 MB` ONNX): `249.87 ms` load
  - `cross-encoder/ms-marco-MiniLM-L-6-v2` (`86.8 MB` ONNX, rev `233902d25c440f23af6f7d6e94d2946bac0bee0a`): `173.28 ms` load
- **Peak RAM:**
  - Both ONNX models co-resident: **`481.48 MB`** (`PeakWorkingSet64`)
  - After `reranker.unload()`: **`338.83 MB`** (`~142.65 MB` released)
- **Average Per-Stage Latency (6-question dev set, 10 rerank candidates):**
  - Dense retrieval: `14.71 ms` | Lexical FTS: `6.46 ms` | RRF: `0.16 ms` | ONNX Reranker: `212.39 ms` | End-to-end (with parent expansion): **`240.19 ms`**

### 4-Mode Comparison (6-Question Labelled Development Set, Record-Deduplicated K=5)

| Mode | CandRecall@20 | Recall@5 | Prec@5 | MRR | nDCG@5 | Cross-Source Coverage | Notes |
|---|---:|---:|---:|---:|---:|---:|---|
| 1. Dense-only (Top-20 -> Top-5) | `1.000` | `0.917` | `0.300` | `0.833` | `0.823` | `0.667` | Strongest single-branch recall & MRR before reranking |
| 2. Full-text-only (`ts_rank_cd`, Top-20 -> Top-5) | `0.917` | `0.917` | `0.300` | `0.722` | `0.727` | `0.667` | Exact identifier strength; lower MRR/nDCG on paraphrases |
| 3. Hybrid + RRF | `1.000` | `0.917` | `0.300` | `0.806` | `0.801` | `0.667` | Preserves 1.000 CandRecall@20; slightly lower MRR than dense-only prior to reranking |
| 4. Hybrid + RRF + ONNX Reranker (10 -> 5) | `0.917` (top-10 pool) | `0.917` | `0.300` | **`0.889`** | **`0.839`** | `0.667` | Highest MRR & nDCG@5 |

---

## 3. Acceptance-Criteria Audit Matrix

| Requirement | Executed Test Case | Verified Assertion |
|---|---|---|
| Query routing & exact SQL bypass | `test_query_router_intents_and_exact_sql_bypass`, `test_end_to_end_...` | `What is the recorded status of PAY-104?` bypasses embeddings/reranker and returns `In Progress` |
| FTS stop words, phrases, OR/AND, operator sanitization | `test_lexical_query_builder_stop_words_phrases_and_operators`, `test_end_to_end_...` | Stop-word-only returns `[]`; `PAY-104 & \| ! ( ) : * '` executes safely |
| RRF formula, deduplication, tie-breaking | `test_rrf_formula_deduplication_and_deterministic_ties` | Matches `1/61 + 1/62`, deduplicates, deterministic rank ties |
| ONNX reranker inference, token guard & ordering | `test_reranker_onnx_pair_validation_and_relevance_ordering` | Relevant > distractor logit; >64 query tokens & >512 pair tokens rejected |
| Paraphrase, source/temporal filters, parent expansion, timeout fallback | `test_end_to_end_retrieval_exact_bypass_hybrid_rerank_filters_and_fallback` | Paraphrase hits sandbox blocker; `source_types=('teams',)` isolated; `timeout=0.0` falls back cleanly |
| Same-workspace ACL, cross-workspace RLS, tombstone, revocation | `test_retrieval_security_acl_rls_parent_revocation_and_tombstone` | `other-scope` & `SEC-201` never appear in evidence or diagnostics; tombstone & revocation enforced |

---

## 4. Tests & Regression Results

| Check | Command | Exit Code | Result |
|---|---|---|---|
| **Backend unit + integration + model + security tests (Modules 01–06)** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m pytest -q -v` (in `backend/`) | `0` | **34 passed, 0 failed, 0 skipped** |
| **Backend lint** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m ruff check .` (in `backend/`) | `0` | `All checks passed!` |
| **Frontend lint, typecheck, test, build (Module 01 regression)** | `npm run lint && npm run typecheck && npm run test && npm run build` (in `frontend/`) | `0` | **2 passed, 0 failed**; built in `1.68s` |

---

## 5. Known Limitations & Remaining Scope

- Cross-source entity linking and structured delivery episodes are deferred to Module 07.
- Pluggable LLM answer generation (Gemini free tier / optional Ollama) is deferred to Module 08.

---

## 6. Gate Status

- **Status:** `PASSED — AWAITING HUMAN APPROVAL`
- **Next Module (not started):** `Module 07 — Entity linking and delivery episodes`
- **Approval Required:** **`GREEN SIGNAL MODULE 06`**
