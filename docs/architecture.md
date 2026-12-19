# Sarathi RAG Demo — Technical Architecture

This document describes the implemented architecture, data flows, and engineering trade-offs for the Sarathi RAG Demo (Profile C Ultra Lite).

---

## 1. Complete End-to-End Architecture

```mermaid
flowchart LR
    UI["React + Vite UI (127.0.0.1:5173)"] -->|HTTPS/HTTP + Bearer| API["FastAPI Backend (127.0.0.1:8000)"]
    API --> AUTH["Demo Auth + RLS Context"]
    AUTH --> PG[("PostgreSQL 16.15 + pgvector 0.8.6\nForced RLS (sarathi_app)")]
    API --> EMB["ONNX BGE-Small (384d)"]
    API --> RR["ONNX MiniLM Reranker"]
    API --> GUARD["Synthetic-Only Provenance Guard"]
    GUARD -->|Synthetic Demo Only| GEM["Gemini 3.5 Flash-Lite (Free Tier)"]
```

## 2. Three-Source Ingestion Pipeline (Markdown, Activity & Multimodal)

```mermaid
flowchart TD
    GH["GitHub Docs + Commits + PRs + Workflows + Deployments"] --> NORM["Canonical Normalizer + Hash"]
    TM["Teams JSON / Graph Conversations"] --> NORM
    JR["Jira Issues + Comments + Attachments"] --> OCR["Local Extraction & Tesseract OCR (PDF/PNG/JPG/DOCX/CSV/TXT/MD)"]
    OCR --> NORM
    NORM --> ID["Deterministic UUIDv5 IDs"]
    ID --> REV["SourceRevision + Tombstone Check + Attachment ACL"]
    REV --> PG[("PostgreSQL (sarathi_app + Forced RLS)")]
```

## 3. GitHub Structural & Recursive Chunking

```mermaid
flowchart TD
    MD["GitHub Markdown"] --> AST["markdown-it-py Heading & Block AST"]
    AST --> PARENT["Parent Section Container"]
    AST -->|"<= 440 tokens"| CHILD["Child Chunk (code/table preserved)"]
    AST -->|"> 440 tokens"| REC["Recursive Token-Aware Split"]
    REC --> CHILD
```

## 4. Teams Conversation, Thread & Temporal Chunking

```mermaid
flowchart TD
    CONV["Teams JSON Messages"] --> CLEAN["BeautifulSoup HTML Clean"]
    CLEAN --> THREAD["Reply-To Thread Grouping"]
    THREAD --> WIN["30-Min Temporal Gap Windowing"]
    WIN --> TCHILD["Teams Window Child Chunks"]
```

## 5. Jira Issue, Field & Event Chunking

```mermaid
flowchart TD
    JIRA["Jira Issue JSON + ADF"] --> STATE["JiraIssueState (Current Fields)"]
    JIRA --> HIST["DeliveryEvent (Changelog/Comments)"]
    STATE --> JCHUNK["Current State Child Chunk"]
    HIST --> ECHUNK["Historical Event Child Chunks"]
```

## 6. Contextual Enrichment & Parent-Child Mapping

```mermaid
flowchart LR
    RAW["raw_text (Source Anchor)"] --> PRE["Contextual Prefix (Source, Repo/Channel, Project, Issue, Lines)"]
    PRE --> ENR["embedding_text (<= 440 tokens)"]
    RAW --> P["parent_chunk_id Link"]
```

## 7. Local Embedding Generation & pgvector Storage

```mermaid
flowchart LR
    ENR["embedding_text"] --> BGE["ONNX BAAI/bge-small-en-v1.5"]
    BGE --> VEC["384-d L2-Normalized Vector"]
    VEC --> PGV[("chunk_embeddings_bge_small_en_v15_384\nvector(384)")]
    ENR --> FTS[("tsvector GIN (english + simple)")]
```

## 8. Hybrid Retrieval & Reciprocal Rank Fusion

```mermaid
flowchart TD
    Q["Authorized Query"] --> RT{"Route?"}
    RT -->|exact_jira_lookup| SQL["Direct SQL Jira Lookup (No LLM)"]
    RT -->|semantic / cross_source| DENSE["Exact pgvector Cosine Top-20"]
    RT -->|semantic / cross_source| LEX["PostgreSQL FTS ts_rank_cd Top-20"]
    DENSE --> RRF["RRF Fusion (k=60) -> Top-10"]
    LEX --> RRF
```

## 9. Cross-Encoder Reranking

```mermaid
flowchart LR
    RRF["Top-10 RRF Candidates"] --> MINILM["ONNX ms-marco-MiniLM-L-6-v2 (max_len=512)"]
    MINILM --> TOP5["Top-5 Selected Evidence"]
    TOP5 --> EXP["Authorized Parent Expansion"]
```

## 10. Entity Linking & Delivery Episodes

```mermaid
flowchart LR
    REC["Active GitHub + Teams + Jira Records"] --> KEYS["Explicit Issue Key & Project Linking"]
    KEYS --> EP["DeliveryEpisode (Facts vs Inferred Risks + Conflicts)"]
    EP --> ACL["Per-Evidence ACL Recheck"]
```

## 11. Gemini Evidence-Grounded Generation

```mermaid
flowchart LR
    PKT["Bounded EvidencePacket (E1..En)"] --> GUARD["Provenance Guard (Synthetic-Only)"]
    GUARD --> GEM["Gemini 3.5 Flash-Lite (JSON Schema)"]
    GEM --> OUT["Claims (fact / reported / inference) + Limitations"]
```

## 12. Citation Validation & Authorization Rechecks

```mermaid
flowchart TD
    OUT["LLM JSON Output"] --> VAL{"Valid Schema & E# IDs?"}
    VAL -->|No| RETRY["1 Repair Retry"]
    VAL -->|Yes| RECHK["Post-Gen RLS, ACL & Revision Recheck"]
    RECHK -->|Changed/Revoked| ECHG["Return evidence_changed (409/discard)"]
    RECHK -->|Valid| RESP["Return Grounded Answer"]
```

## 13. PostgreSQL Database Relationships

```mermaid
erDiagram
    WORKSPACES ||--o{ ACCESS_SCOPES : grants
    WORKSPACES ||--o{ SOURCE_RECORDS : scopes
    SOURCE_RECORDS ||--o{ SOURCE_REVISIONS : versions
    SOURCE_RECORDS ||--o{ CHUNKS : splits
    CHUNKS ||--o| CHUNK_EMBEDDINGS_BGE_SMALL : embeds
    WORKSPACES ||--o{ DELIVERY_EPISODES : synthesizes
```

---

## Technology Trade-Offs

- **PostgreSQL + pgvector vs separate vector DB:** One transactional ACID database stores records, ACLs, vectors, FTS, and episodes with forced Row-Level Security, avoiding sync drift between a relational store and an external vector DB.
- **Source-aware chunking vs fixed-size chunking:** Preserves Markdown code/tables, Teams reply chains, and Jira field vs changelog boundaries, keeping citations exact.
- **384d `BGE-Small` vs 1024d `BGE-M3`:** Fits 8 GB RAM (`514.23 MB` peak RSS, `215 MB` cache) with `15.31 ms` per-chunk embedding while achieving `100%` Candidate Recall@20 on our evaluation set.
- **ONNX Runtime vs PyTorch:** Eliminates ~2 GB PyTorch footprint on CPU-only Windows while delivering `238 ms` p50 MiniLM reranking.
- **Exact cosine search vs HNSW:** Zero recall loss on demo corpus size (`22.73 ms` p50), avoiding HNSW index overhead and filtered-recall degradation.
- **Hybrid + Reranking vs Dense-only:** Raised cross-source coverage from `60%` (3/5) to `80%` (4/5), MRR from `0.9375` to `1.0000`, and nDCG@5 from `0.8995` to `0.9430`.
- **Gemini 3.5 Flash-Lite free tier vs local Ollama:** Respects 8 GB RAM for synthetic demos (`1.45 s` p50 generation) while keeping `OllamaOptionalProvider` pluggable for private data when higher-RAM hardware is used.
