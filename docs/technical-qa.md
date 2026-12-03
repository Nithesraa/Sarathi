# Sarathi RAG Demo — Technical Interview & Company Q&A

1. **Why did you choose these chunking techniques?**
   Each application has different structure: GitHub Markdown relies on heading/code/table boundaries, Teams relies on reply threads and 30-minute temporal windows, and Jira distinguishes current ticket state from immutable changelog events. Preserving those boundaries keeps citations accurate and prevents splitting code blocks or Q&A replies.

2. **Why not use one common chunking algorithm?**
   A single fixed-character splitter breaks Markdown tables, detaches Teams replies from their parent questions, and mixes current Jira status with historical transitions.

3. **Why 384 embedding dimensions?**
   384-d vectors (`BAAI/bge-small-en-v1.5`) fit comfortably within our 8 GB RAM budget (`514.23 MB` peak RSS) and fast CPU ONNX inference (`15.31 ms`/chunk) while achieving `100%` initial Candidate Recall@20 on our evaluation set.

4. **Why BGE-Small instead of BGE-M3?**
   `BAAI/bge-m3` (568M params, 1024d) plus a 568M reranker exceeds the safe memory headroom on an 8 GB RAM laptop (~820–1,100 MB available RAM). Profile C Ultra Lite uses `BAAI/bge-small-en-v1.5` (384d ONNX, `215 MB` total cache for both ONNX models).

5. **Why PostgreSQL + pgvector?**
   One transactional database holds canonical records, revisions, ACLs, vectors, GIN full-text search, and delivery episodes under forced Row-Level Security (`sarathi_app`), eliminating cross-store sync drift and ACL bypasses.

6. **Why use exact cosine search instead of HNSW?**
   At demo corpus scale, exact cosine distance in pgvector runs in `22.73 ms` p50 with zero approximate-index recall loss, especially when combined with selective workspace/ACL/source filters.

7. **Why PostgreSQL FTS instead of BM25?**
   PostgreSQL provides native `tsvector` + GIN with `ts_rank_cd` (cover-density ranking) inside the same RLS-enforced transaction. We use dual configs (`english` for prose, `simple` for exact identifiers like `PAY-104`) and never mislabel it as BM25.

8. **How does hybrid retrieval work?**
   Non-exact queries run both pgvector exact cosine (`Top-20`) and PostgreSQL FTS + `entity_keys` boost (`Top-20`) under RLS, merge them with Reciprocal Rank Fusion, rerank the top 10, and expand parent context for the top 5.

9. **How does Reciprocal Rank Fusion work?**
   RRF scores each candidate as $\sum_i \frac{1}{k + \text{rank}_i(d)}$ with $k=60$, combining incompatible cosine similarity and `ts_rank_cd` scales without score calibration.

10. **Why is reranking necessary?**
    Bi-encoder embeddings and FTS score query-document terms independently; the cross-encoder (`ms-marco-MiniLM-L-6-v2`) attends across query and chunk together to promote exact multi-constraint matches.

11. **What improvement did reranking produce?**
    On our 16-question retrieval evaluation, adding MiniLM reranking raised MRR from `0.9271` to `1.0000`, nDCG@5 from `0.9024` to `0.9430`, Precision@5 from `0.3208` to `0.3854`, and complete cross-source coverage from `60%` (3/5) to `80%` (4/5), at `238.37 ms` p50 rerank cost.

12. **How do you link information across applications?**
    Deterministic entity linking extracts explicit issue keys (`PAY-104`, `SEC-201`) and workspace-scoped project mappings into `delivery_episodes`, keeping uncertain links separate and rechecking per-evidence ACLs.

13. **How do you prevent hallucinations?**
    Strict JSON schema (`fact`, `reported`, `inference`, `proposed_action`, `insufficient_evidence`), untrusted-data prompt framing, bounded `EvidencePacket`, exact SQL bypass for status/assignee lookups, and abstention when evidence is missing.

14. **How do you validate citations?**
    `validate_and_build_citations` verifies every material claim cites at least one server-assigned `E#` ID present in the authorized `EvidencePacket`, runs 1 repair retry on invalid JSON/IDs, and maps `E#` back to verified `record_id` + `revision_id`.

15. **How do you prevent unauthorized data retrieval?**
    Every DB transaction runs as restricted `sarathi_app` (`NOSUPERUSER`, `NOBYPASSRLS`, non-owner) with transaction-local `SET LOCAL` RLS context, SQL scope filters, and post-generation/poll ACL & revision rechecks.

16. **How do you handle source revisions and deletion?**
    Re-ingestion hashes payloads; edits create a new active `SourceRevision`, mark old chunks inactive, and re-index. Deletions create tombstones and `is_deleted=True`, immediately excluding them from retrieval, episodes, and pending query polls (`evidence_changed`).

17. **Why use ONNX Runtime?**
    ONNX Runtime runs CPU inference for `BGE-Small` (`288.67 ms` load) and `MiniLM` (`177.73 ms` load) without installing ~2 GB of PyTorch dependencies.

18. **Why use Gemini instead of Ollama?**
    On an 8 GB RAM laptop, running a local 1.7B–4B Ollama model alongside PostgreSQL, FastAPI, ONNX models, and a browser risks OOM/swapping. `gemini-3.5-flash-lite` free tier handles synthetic demo synthesis (`1.45 s` p50) while `OllamaOptionalProvider` remains pluggable for higher-RAM private deployments.

19. **Can confidential company data be processed?**
    **Not with the Gemini free-tier provider.** A fail-closed provenance guard blocks confidential questions, live connectors, mixed, and unknown-provenance records (`0` outbound Gemini calls). Confidential data requires local Ollama on approved hardware.

20. **How would you scale the system?**
    Move to Profile A/B hardware (GPU or >= 32 GB RAM), add HNSW vector indexing after filtered-recall benchmarking, run background ingestion workers, and enable SSO + tenant-managed local LLM hosting.

21. **What are the current limitations?**
    Synthetic fixtures only (`live_unverified` connectors), single-turn Q&A by default, Gemini free-tier 15 RPM limit, and multi-hop unmentioned Jira dependencies (`EV-CS-02`) requiring explicit keys or dependency-graph expansion.
