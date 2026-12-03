# Sarathi RAG Demo — Workspace Execution Rules

Follow `Sarathi_RAG_Antigravity_Implementation_Plan_v4.md` as the authoritative implementation specification.

## Mandatory Module-by-Module Execution Protocol

1. **One module at a time.** Never implement more than the currently approved module. Never start the next module automatically, even if all tests pass.
2. **Explicit human gate required.** After completing a module, update `PROGRESS.md` and save the module test report to `docs/test-reports/module-XX.md`, present actual results, and **STOP**. Only the human's explicit `GREEN SIGNAL MODULE XX` (or explicit equivalent naming the module) authorizes starting the next module.
3. **Reading scope.** For every module after Module 00, read Sections 1–3, Section 12, `PROGRESS.md`, and only the sections cited by the current module. Do not rewrite or redesign the architecture or technology stack without explicit human approval.
4. **Testing and honesty.**
   - Execute all mandatory unit, integration, lint, typecheck, and regression tests for the current and all previous modules.
   - Never suppress failing tests, lower acceptance thresholds, fabricate test results, hardcode answers, or simulate successful integrations.
   - Use real PostgreSQL + pgvector and real local models (embeddings, reranker, Ollama) for integration/smoke gates.
5. **Security and environment boundaries.**
   - Zero required paid APIs or SaaS; use free, locally hosted technologies.
   - Start with synthetic fixtures before any authorized company data.
   - Keep `postgres_admin` and `sarathi_owner` credentials separate from the runtime backend (`sarathi_app` only, non-superuser, non-owner, no `BYPASSRLS`).
   - Revalidate permissions and revisions before returning any evidence, citations, diagnostics, cached results, or episodes.
   - Do not install system-wide software, pull models, or expose public ports without explicit human approval.
