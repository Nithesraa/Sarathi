# Module 05 — Local Embeddings, pgvector Storage and Full-Text Indexing Report

**Module:** `05 — Embeddings, pgvector storage and full-text indexing`  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Date:** `2026-12-03`  
**Workspace:** `D:\Pearl_Thoughts\sarathi-rag-demo`  

---

## 1. Implemented Deliverables

1. **CPU-Only ONNX Runtime Embedding Provider (`backend/app/embeddings/provider.py`):**
   - `BgeSmallOnnxProvider` running `BAAI/bge-small-en-v1.5` (`onnx/model.onnx`, `126.93 MB`, pinned revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`, cached in `D:\sarathi-cache\huggingface`).
   - Dimension: `384`, `max_seq_length=512`, `batch_size=1`, CPU `onnxruntime==1.20.1` (`11.3 MB` wheel, zero PyTorch, zero CUDA).
   - Documented query instruction prefix (`"Represent this sentence for searching relevant passages: "`), CLS pooling, L2 normalization, finite/nonzero checks, and strict tokenizer length guard (never silent truncation).
2. **Alembic Migration `0002_embedding_table_and_fts` (`backend/migrations/versions/0002_embedding_table_and_fts.py`):**
   - Created model-versioned table `chunk_embeddings_bge_small_en_v15_384` (`vector(384)`, `CheckConstraint('dimension = 384')`, `UniqueConstraint('chunk_id', 'model_id', 'model_revision')`).
   - Enabled and forced PostgreSQL Row-Level Security (`chunk_embeddings_bge_small_en_v15_384_ws_scope_isolation`) and granted DML to `sarathi_app`.
   - Added `search_vector_simple` (`TSVECTOR` + GIN index) alongside `search_vector` (`english` `TSVECTOR` + GIN index) on `chunks`.
3. **Indexing & Search Service (`backend/app/embeddings/indexing.py`):**
   - `index_workspace_chunks`: validates dimension/table/revision, invalidates stale/deleted/mismatched embeddings, computes embeddings outside DB locks, and revalidates revision/content hash/active state before committing `ready` + `tsvector` updates.
   - `exact_vector_search` (pgvector cosine distance `<=>`), `full_text_search_basic` (`ts_rank_cd` on `english` + `simple`, explicitly not BM25), and `exact_jira_identifier_lookup` (B-tree SQL on `jira_issues`).

---

## 2. Measured Performance, Storage & Counts

- **Model download size:** `126.93 MB` (`onnx/model.onnx`) + `11.3 MB` (`onnxruntime` wheel)
- **Model loading time:** `252.4 ms`
- **Single-chunk embedding time:** `8.85 ms` (total 40-chunk indexing across both workspaces completed inside the 7.90s full test run)
- **Peak RAM during inference (`PeakWorkingSet64`):** `314.25 MB`
- **Vector dimension verified:** `384` (all finite, L2-normalized `||v|| ≈ 1.0`)
- **Workspace `demo-payment` (`payment-reader`):**
  - GitHub: `10` ready (`0` pending, `0` failed)
  - Teams: `10` ready (`0` pending, `0` failed)
  - Jira: `14` ready (`0` pending, `0` failed)
  - Total embeddings: `34`
- **Workspace `demo-restricted` (`security-reader`):**
  - GitHub: `2` ready, Teams: `2` ready, Jira: `2` ready (`0` pending, `0` failed)
  - Total embeddings: `6`
- **Repeat indexing idempotency:** `0` new embeddings created, `>= 34` skipped idempotently.

### Sample Real Search Outputs (`demo-payment`)
- **Exact Cosine Search (`"Why is PAY-104 Friday release at risk?"`):**
  1. `github` (`0.7204`): `## Risk & Escalation Policy — If sandbox credentials or test merchant accounts...`
  2. `teams` (`0.6906`): `[2026-11-24T09:00:00Z] Kavita Rao (EM) (T1): Morning team — can the PAY-104...`
  3. `github` (`0.6868`): `# Payment Gateway v2 Release Plan (PAY-104)...`
- **PostgreSQL Full-Text Search (`"PAY-104"`, `ts_rank_cd`):**
  1. `github` (`0.6365`): `# Payment Gateway v2 Release Plan (PAY-104)...`
  2. `teams` (`0.6133`): `[2026-11-24T09:00:00Z] Kavita Rao (EM) (T1)...`
  3. `jira` (`0.4369`): `Issue: PAY-104 — Integrate Merchant Payment Gateway v2...`

---

## 3. Acceptance-Criteria Audit Matrix

| Requirement | Executed Test Case | Verified Assertion |
|---|---|---|
| Real 384d finite normalized inference & no truncation | `test_bge_small_onnx_inference_normalization_and_no_truncation` | Shape 384, finite, norm ≈ 1.0, query>unrelated similarity, >512 tokens raises `ValueError` |
| Dimension, table & revision mismatch rejected | `test_dimension_table_and_revision_mismatch_rejected` | `validate_embedding_config` raises `ValueError` for 1024d, wrong table, wrong revision |
| Exact cosine, paraphrase, FTS, Jira SQL, idempotency, RLS | `test_full_indexing_exact_cosine_fts_idempotency_and_rls` | Both workspaces indexed; repeat creates 0; paraphrase finds sandbox blocker; FTS finds `PAY-104`; RLS blocks unset/cross-workspace |
| Stale in-flight write, tombstone, failure recovery | `test_stale_write_protection_revision_invalidation_tombstone_and_failure_recovery` | In-flight tombstone aborts write (`stale_writes_aborted >= 1`); failed chunk recovers to `ready` |

---

## 4. Tests & Regression Results

| Check | Command | Exit Code | Result |
|---|---|---|---|
| **Backend unit + integration + model + security tests (Modules 01–05)** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m pytest -q -v` (in `backend/`) | `0` | **28 passed, 0 failed, 0 skipped** |
| **Backend lint** | `D:\sarathi-cache\envs\sarathi-rag\python.exe -m ruff check .` (in `backend/`) | `0` | `All checks passed!` |
| **Frontend lint, typecheck, test, build (Module 01 regression)** | `npm run lint && npm run typecheck && npm run test && npm run build` (in `frontend/`) | `0` | **2 passed, 0 failed**; built in `1.82s` |

---

## 5. Known Limitations & Remaining Scope

- RRF fusion, full lexical query builder, cross-encoder reranking, entity linking, and Gemini/Ollama generation are deferred to Modules 06–08.
- Exact cosine search is used (no HNSW index yet, per specification).

---

## 6. Gate Status

- **Status:** `PASSED — AWAITING HUMAN APPROVAL`
- **Next Module (not started):** `Module 06 — Vector + full-text retrieval, RRF and reranking`
- **Approval Required:** **`GREEN SIGNAL MODULE 05`**
