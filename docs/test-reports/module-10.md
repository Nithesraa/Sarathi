# Module 10 Test Report — Evaluation, Security and Performance

**Date:** 2026-12-03  
**Module:** 10 — Evaluation, Security and Performance  
**Status:** `PASSED — AWAITING HUMAN APPROVAL`  
**Artifacts:**
- `evaluation/final_questions.json`
- `evaluation/retrieval_results.json`
- `evaluation/generation_results.json`
- `evaluation/security_results.json`
- `evaluation/performance_results.json`
- `docs/evaluation-report.md`

---

## 1. Acceptance-Criteria Mapping

| Gate | Threshold / Requirement | Measured Result | Status |
|---|---|---|---|
| Frozen 20-question dataset | 4 GitHub, 4 Teams, 4 Jira, 5 Cross-source, 3 Temporal/Unanswerable/Security; separate from dev set | 20 questions frozen in `evaluation/final_questions.json` | PASSED |
| Candidate Recall@20 (approved Profile C Ultra Lite) | `>= 90%` | `100%` initial branch recall (`dense`, `lexical`, `hybrid_rrf`); `93.75%` post-rerank evidence recall (`hybrid_rrf_rerank`) | PASSED |
| Final Recall@5 (approved Profile C Ultra Lite) | `>= 80%` | `93.75%` (`hybrid_rrf`, `hybrid_rrf_rerank`) | PASSED |
| Complete cross-source coverage | `>= 80%` (4 of 5) | `80.0%` (4 of 5 on `hybrid_rrf_rerank`) | PASSED |
| Exact structured lookups | `100%` | `100%` (`2/2`: `EV-JR-01`, `EV-JR-02`, bypassed Gemini) | PASSED |
| Citation integrity & factual support | `100%` integrity; `>= 90%` factual support | `100%` integrity (`20/20`); **`100.0%` factual citation support (`36/36` material claims)** | PASSED |
| Answer correctness (manual rubric) | `>= 85%` | `94.4%` (`17/18` answerable; `EV-CS-02` honest partial) | PASSED |
| Abstention on unanswerable/security | `100%` | `100%` (`2/2`: `EV-UNANS-01`, `EV-SEC-01`) | PASSED |
| Synthetic-only Gemini guard & strict policy | `0` outbound calls on blocked inputs; strict provenance + question guard | `0` outbound calls (`SECURITY_ALL_PASSED: True`); enforces `app_mode=fixture`, `ws.is_synthetic`, `rev.raw_payload.is_synthetic`, and `validate_question_for_external_llm` | PASSED |
| Free-tier API usage & billing | Free tier only, no paid billing | `18` calls (`15,893` in / `2,495` out tokens) on `gemini-3.5-flash-lite`; paid billing disabled | PASSED |
| Mandatory security tests | RLS, ACL, pool isolation, revocation, prompt injection, XSS, path traversal | Mapped across `test_canonical_and_rls.py`, `test_retrieval_and_reranking.py`, `test_delivery_episodes.py`, `test_generation_and_api.py`, `evaluation/security_results.json`, and `sarathi.spec.ts` | PASSED |
| Backend lint & regression | `ruff check .` + `pytest -q` | `All checks passed!`, `41 passed, 1 warning in 32.10s` | PASSED |
| Frontend lint, typecheck, test, build | `eslint`, `tsc`, `vitest`, `vite build` | `3/3` Vitest passed, built in `2.20s`, exit `0` | PASSED |
