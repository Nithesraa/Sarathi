# Module 09 Test Report — Complete Frontend Development and Backend Integration

**Date:** 2026-12-03  
**Module:** 09 — Complete Frontend Development and Backend Integration  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Stack:** React 18 + TypeScript + Vite 6 + Tailwind CSS v4 + Lucide React + Playwright (Chromium in `D:\sarathi-cache\ms-playwright`)

---

## 1. Implemented Frontend Screens & Components

- **Application Shell & Auth (`frontend/src/App.tsx`, `frontend/src/components/AppShell.tsx`):**
  - Ivory/warm-neutral canvas (`#f7f6f2`), deep forest-green sidebar (`#122b23`), emerald accents, Lucide icons, responsive desktop/mobile drawer, workspace selector restricted to authorized workspaces, `Synthetic demo` badge, live system readiness indicator, and demo principal login/logout (`demo-analyst`, `demo-restricted`) clearing cached workspace state on switch/sign-out.
- **Typed API Client & Security Utilities (`frontend/src/api/client.ts`, `frontend/src/utils/sanitize.ts`):**
  - Typed wrappers for `/api/health/ready`, `/api/v1/demo/session`, `/api/v1/workspaces`, `/api/v1/overview`, `/api/v1/sources`, `/api/v1/ingestions`, `/api/v1/jobs/{job_id}`, `/api/v1/chunks`, `/api/v1/episodes`, `/api/v1/query`, `/api/v1/queries/{query_id}`, and `/api/v1/evidence/{record_id}`.
  - `sanitizeExternalUrl` allows only `http:` / `https:`; all source/claim text is rendered as plain React text (zero `dangerouslySetInnerHTML`, zero raw HTML execution).
- **Overview Dashboard (`frontend/src/screens/OverviewScreen.tsx`):**
  - Live counts from `/api/v1/overview` and `/api/v1/episodes` (6 GitHub docs, 3 Teams conversations / 10 chunks, 9 Jira issues, 34 indexed chunks ready/pending/failed, `BAAI/bge-small-en-v1.5` 384d, `cross-encoder/ms-marco-MiniLM-L-6-v2`, `gemini:gemini-3.5-flash-lite`, PostgreSQL + pgvector readiness, recent jobs, and 9 delivery episodes). Zero hardcoded counts.
- **Ask Sarathi (`frontend/src/screens/AskSarathiScreen.tsx`):**
  - Suggested approved synthetic questions, optional GitHub/Teams/Jira source filters, `AbortController` cancel button, real async polling (`async_mode: true`) displaying actual backend pipeline stages (`Routing` -> `Retrieving` -> `Reranking` -> `Generating` -> `Validating` -> `Completed`), grounded claims grouped by Recorded Facts / Reported Statements / Inferred Delivery Risks / Proposed Human Actions / Limitations, inline clickable citations, copy button, freshness & latency, and link to Retrieval Inspector.
- **Data Sources (`frontend/src/screens/DataSourcesScreen.tsx`):**
  - Separate GitHub, Teams, and Jira cards with `fixture` / `live_unverified` mode badges, authorized record counts, last sync timestamps, sync controls, and persisted job status.
- **Chunk Explorer (`frontend/src/screens/ChunkExplorerScreen.tsx`):**
  - Filterable by source, issue key, project key, and parent containers; paginated; side-by-side / toggled Original Source Text vs Contextually Enriched Embedding Text, chunking technique/version, token count, record/revision/parent IDs, embedding model/dimension, index state, and "Open original evidence".
- **Retrieval Inspector (`frontend/src/screens/RetrievalInspectorScreen.tsx`):**
  - Displays evaluated question, query route, reranking executed/skipped + fallback reason, per-stage actual latencies, candidate counts, before-vs-after ranking table (`Chunk | Source | Dense Rank (Cosine) | Lexical Rank (PG FTS) | RRF Rank | Reranked Rank | Selected`), and expandable authorized child + parent context. Never labels PostgreSQL FTS as BM25 and never shows scores as confidence percentages.
- **Delivery Episodes (`frontend/src/screens/DeliveryEpisodesScreen.tsx`):**
  - Issue-centric cards displaying recorded Jira state, owner/assignee, requirements, commitments, reported blockers, dependencies, conflicting evidence, inferred risks, proposed human actions (read-only; no auto-writebacks), timeline, and supporting citations.
- **Evidence Drawer (`frontend/src/components/EvidenceDrawer.tsx`):**
  - Accessible `role="dialog"` with Escape close and focus management; fetches `/api/v1/evidence/{record_id}?workspace_id=...` on every open; shows author, timestamps, revision, hash, source locator, safe excerpt, and sanitized external URL or internal fixture reference `sarathi://evidence/{record_id}`.

---

## 2. Minimal Read-Only Backend Additions

- `GET /api/v1/overview` in `backend/app/api/routes.py`: authorized workspace counts, non-secret runtime config, and recent `IndexJob` rows.
- `GET /api/v1/chunks`: added optional `issue_key` and `project_key` filters in `backend/app/chunking/service.py`.
- `GET /api/v1/evidence/{record_id}`: enriched `EvidenceOut` with `event_time`, `ingested_at`, `author`, `source_locator`, and `is_synthetic`.
- `POST /api/v1/ingestions`: recomputes `build_workspace_episodes` after ingestion so Overview and Delivery Episodes stay synchronized.
- `backend/app/generation/orchestrator.py`: added `selected_evidence` (with `parent_text`) to `diagnostics` when `include_debug=true`.

---

## 3. Verification & Test Results

- **Frontend Lint (`npm run lint`):** `eslint .` -> Exit `0`
- **Frontend Typecheck (`npm run typecheck`):** `tsc --noEmit` -> Exit `0`
- **Frontend Unit & Component Tests (`npm run test`):** `vitest run tests` -> **`3 passed` (1 file, 297ms)**
  - `sanitizeExternalUrl`: allows `http`/`https`, rejects `javascript:`, `data:`, `file:`
  - Backend unavailable state on `/api/health/ready` failure
  - Demo login, live overview counts, `quota_exhausted` handling, and literal `<script>` XSS safety
- **Production Build (`npm run build`):** `tsc -b && vite build` -> Built in `1.80s` (`dist/assets/index-BZ4-e8pz.js 230.74 kB`, exit `0`)
- **Playwright Browser E2E (`npx playwright test --reporter=list`):** **`2 passed (9.3s)`**
  1. `full demo journey, visual screenshots, and mobile responsiveness` (**6.9s**, live FastAPI + PostgreSQL + ONNX + `gemini-3.5-flash-lite`):
     - Demo auth -> Overview -> Data Sources (`Import All Fixtures`) -> Chunk Explorer -> Delivery Episodes (`PAY-104`) -> Ask Sarathi exact Jira lookup (`Exact SQL Lookup (LLM bypassed)`) -> Ask Sarathi cross-source `PAY-104` (`2.44s` end-to-end, `1.92s` generation, `478.11 ms` retrieval) -> Evidence Drawer + `Escape` close -> Retrieval Inspector -> Mobile viewport (`390x844`).
  2. `single-source filters, insufficient evidence, quota, backend down, 403, XSS, and workspace switch` (**1.1s**):
     - Verified GitHub/Teams/Jira queries, `insufficient_evidence` limitations rendering, `quota_exhausted`, `403` cross-workspace denial, network/backend down, `<img onerror>` XSS non-execution, and `demo-restricted` workspace isolation.
- **Backend Regression (`ruff check . && pytest -q`):** `All checks passed!`, **`41 passed, 1 warning in 27.11s`** (upstream `starlette/testclient.py` `anyio.abc.BlockingPortal` deprecation warning).

---

## 4. Visual Inspection Screenshots (`docs/test-reports/screenshots/`)

- `01-overview.png` — Overview Dashboard (live counts, runtime config, jobs, episodes)
- `02-ask-sarathi-cross-source.png` — Ask Sarathi cross-source `PAY-104` grounded answer (`2.44 s`, 3 citations)
- `03-chunk-explorer.png` — Chunk Explorer side-by-side original vs enriched embedding text
- `04-retrieval-inspector.png` — Retrieval Inspector before-vs-after ranking table & stage timings
- `05-delivery-episodes.png` — Delivery Episodes `PAY-104` facts vs inferred risks & actions
- `06-evidence-drawer.png` — Accessible Evidence Drawer with Jira `PAY-104` active revision
- `07-mobile-layout.png` — Responsive mobile viewport (`390x844`)

---

## 5. Accessibility, Known Limitations & Next Steps

- **Accessibility:** Keyboard-navigable buttons/inputs, visible focus rings, `aria-current="page"`, `role="dialog"` + `aria-modal="true"` + `Escape` close in Evidence Drawer and mobile drawer, and `role="alert"` / `role="status"` live regions.
- **Known Limitations:** Live connector mode remains `live_unverified` until authorized company tenant testing; single-turn Q&A by default per spec.
- **Next Module (Not Started):** Module 10 — Evaluation, security and performance (requires `GREEN SIGNAL MODULE 09`).
