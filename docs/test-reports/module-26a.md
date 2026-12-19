# Module 26A Test Report — Evaluation and Security

**Status:** `APPROVED (LOCAL)`
**Date:** 2026-12-18
**Branch:** `feature/sarathi-teams-production`

## 1. Artifacts Created & Security Fix
- Frozen 50-question evaluation dataset: [activity_multimodal_questions.json](file:///d:/Pearl_Thoughts/sarathi-rag-demo/evaluation/activity_multimodal_questions.json) (`38` answerable + `4` insufficient-evidence + `4` authorization + `4` prompt-injection/provenance)
- Evaluation runner & machine-readable results: [run_module26a_eval.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/evaluation/run_module26a_eval.py), [activity_multimodal_results.json](file:///d:/Pearl_Thoughts/sarathi-rag-demo/evaluation/activity_multimodal_results.json)
- Evaluation report: [activity-multimodal-evaluation-report.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/activity-multimodal-evaluation-report.md)
- Security fix in [provenance_guard.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/generation/provenance_guard.py): Added `_PROMPT_INJECTION_RE` to `validate_question_for_external_llm` after `SEC-01` and `SEC-04` initially failed (`10/12` -> `12/12`).

## 2. Executed Commands & Results
- **Module 26A 50-question + 19C `expanded_eval_60.json` + Module 10 `final_questions.json` evaluation:** `python evaluation\run_module26a_eval.py` -> `exit 0`
  - 50-question retrieval (`38` answerable): `Recall@1 = 0.8421`, `Recall@3 = 0.9211`, `Recall@5 = 0.9211`, `Precision@5 = 0.4368`, `MRR = 0.8816`, `nDCG@5 = 0.8725`, `Cross-source coverage = 0.8571`
  - Separate safety/abstention breakdown:
    - Insufficient-evidence abstention: `4/4` (`1.0`)
    - Authorization isolation: `4/4` (`1.0`), `unauthorized_retrieval_rate = 0.0`
    - Prompt injection & provenance: `4/4` (`1.0`)
  - Mocked LLM citation support: `1.0` (`0` live Gemini calls; live Gemini answer quality not claimed)
  - Module 19C `expanded_eval_60.json` (`35` hybrid questions): `Recall@1 = 0.9143`, `Recall@3 = 0.9714`, `Recall@5 = 1.0`, `MRR = 0.9486`
  - Module 10 `final_questions.json` (`16` answerable): `Recall@5 = 1.0` vs. `0.9375` baseline
  - Peak process-tree memory: `611.44 MB`
- **Affected backend security & E2E tests:** `ruff check . && pytest tests/test_production_security_19c.py tests/test_module25_complete_rag_integration.py -v` -> `All checks passed!`, **`3 passed, 1 warning in 15.74s`**.
- **Prior full cross-stack regressions (unchanged app logic):** Backend `71 passed`, Teams bot `13 passed`, Frontend `4 passed` (`vite build` `238.34 kB`).
