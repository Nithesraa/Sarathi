# Sarathi RAG Demo — FastAPI Contract

All `/api/v1/*` endpoints require `Authorization: Bearer <demo-token>` (except `POST /api/v1/demo/session` and `/health/*`) and enforce server-side workspace ACL + PostgreSQL Row-Level Security.

| Method & Path | Purpose |
|---|---|
| `GET /health/live` | Liveness probe (`status: alive`) |
| `GET /health/ready` | Readiness probe: PostgreSQL, `pgvector_installed`, `sarathi_app` role safety, and LLM config (no secrets) |
| `POST /api/v1/demo/session` | Authenticate synthetic demo principal (`demo-analyst`, `demo-restricted`) and return token + authorized workspaces |
| `GET /api/v1/workspaces` | List workspaces authorized for the current principal |
| `GET /api/v1/overview?workspace_id=...` | Workspace source counts, chunk index state counts, episode count, non-secret runtime config, and recent jobs |
| `GET /api/v1/sources?workspace_id=...` | Connector status (`fixture` or `live_unverified`), authorized record counts, last sync, and errors |
| `POST /api/v1/ingestions` | Trigger authorized fixture ingestion + chunking + embedding + FTS + episode recomputation (`202`) |
| `GET /api/v1/jobs/{job_id}?workspace_id=...` | Poll persisted `IndexJob` status |
| `GET /api/v1/chunks?workspace_id=...` | Paginated Chunk Explorer (`source_type`, `chunk_type`, `issue_key`, `project_key`, `include_parents`, `limit`, `offset`) |
| `GET /api/v1/episodes?workspace_id=...` | Authorized cross-source `DeliveryEpisode` list (`issue_key`, `project_key`, `source_type`) |
| `POST /api/v1/query` | Execute or start async RAG query (`include_debug`, `async_mode`, `source_types`) |
| `GET /api/v1/queries/{query_id}?workspace_id=...` | Poll async query stages with mandatory ACL & revision revalidation (`evidence_changed` if mutated) |
| `GET /api/v1/evidence/{record_id}?workspace_id=...` | Fetch active authorized evidence excerpt, author, timestamps, revision, safe locator, and attachment/activity metadata (`filename`, `page_number`, `extraction_method`, `ocr_confidence`, `commit_sha`, `environment`, `status`) |
| `POST /api/v1/teams/query` | Service-to-service Teams RAG query submission (HMAC-SHA256 signed with `X-Sarathi-Service-Id`, `X-Sarathi-Timestamp`, `X-Sarathi-Nonce`, `X-Sarathi-Signature`; fail-closed pilot allowlist + synthetic question policy) |
| `GET /api/v1/teams/queries/{query_id}` | Service-to-service Teams query status & validated result polling (HMAC-SHA256 signed; rechecks evidence revisions and authorization on poll) |
