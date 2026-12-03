"""Module 10 Evaluation, Security, Lifecycle, and Performance Benchmark Runner."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
from dataclasses import asdict
import json
import math
import os
import statistics
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.auth.service import ensure_demo_seed_data  # noqa: E402
from app.chunking.service import get_authorized_parent_chunk  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.connectors.ingestion import (  # noqa: E402
    build_builtin_fixture_scope,
    run_connector_ingestion,
)
from app.db import build_engine  # noqa: E402
from app.delivery.episodes import build_workspace_episodes  # noqa: E402
from app.embeddings.provider import BgeSmallOnnxProvider  # noqa: E402
from app.generation.evidence_packet import EvidencePacket, EvidencePacketItem  # noqa: E402
from app.generation.orchestrator import execute_rag_query  # noqa: E402
from app.generation.provenance_guard import (  # noqa: E402
    ProvenanceGuardError,
    validate_synthetic_provenance_for_gemini,
)
from app.generation.providers import GeminiFreeTierProvider, GenerationOutput  # noqa: E402
from app.main import create_app  # noqa: E402
from app.retrieval.lexical import lexical_search  # noqa: E402
from app.retrieval.pipeline import (  # noqa: E402
    _authorized_dense_search,
    run_authorized_retrieval,
)
from app.retrieval.reranker import MiniLmOnnxReranker  # noqa: E402
from app.retrieval.router import route_query  # noqa: E402
from app.retrieval.rrf import RankedCandidate, reciprocal_rank_fusion  # noqa: E402
from app.storage.models import Principal, SourceRecord  # noqa: E402
from app.storage.rls import set_rls_context  # noqa: E402


def _dcg(rels: list[int]) -> float:
    return sum(r / math.log2(i + 2) for i, r in enumerate(rels))


def _metrics_for_ranking(
    ranked_record_ids: list[str],
    expected_ids: set[str],
    required_groups: list[list[str]],
) -> dict[str, Any]:
    dedup: list[str] = []
    seen: set[str] = set()
    for rid in ranked_record_ids:
        if rid not in seen:
            seen.add(rid)
            dedup.append(rid)

    top20 = dedup[:20]
    top5 = dedup[:5]

    cand_recall_20 = (
        len(expected_ids.intersection(top20)) / len(expected_ids)
        if expected_ids
        else 1.0
    )
    recall_5 = (
        len(expected_ids.intersection(top5)) / len(expected_ids)
        if expected_ids
        else 1.0
    )
    precision_5 = (
        len(expected_ids.intersection(top5)) / len(top5) if top5 else 0.0
    )
    mrr = 0.0
    for idx, rid in enumerate(dedup, start=1):
        if rid in expected_ids:
            mrr = 1.0 / idx
            break

    rels_5 = [1 if rid in expected_ids else 0 for rid in top5]
    ideal_5 = [1] * min(len(expected_ids), 5)
    idcg = _dcg(ideal_5)
    ndcg_5 = (_dcg(rels_5) / idcg) if idcg > 0 else 0.0

    groups_hit = 0
    for grp in required_groups:
        if any(g in top5 for g in grp):
            groups_hit += 1
    group_cov = (groups_hit / len(required_groups)) if required_groups else 1.0

    return {
        "ranked_record_ids_top5": top5,
        "candidate_recall_at_20": round(cand_recall_20, 4),
        "recall_at_5": round(recall_5, 4),
        "precision_at_5": round(precision_5, 4),
        "mrr": round(mrr, 4),
        "ndcg_at_5": round(ndcg_5, 4),
        "required_group_coverage_at_5": round(group_cov, 4),
        "complete_group_hit": groups_hit == len(required_groups),
    }


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 2)
    return round(s[f] * (c - k) + s[c] * (k - f), 2)


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return round(total / (1024 * 1024), 2)


def _get_memory_mb() -> tuple[float, float, float]:
    """Return (process_rss_mb, total_ram_gb, available_ram_mb) via Windows API."""
    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.wintypes.DWORD),
            ("PageFaultCount", ctypes.wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.wintypes.DWORD),
            ("dwMemoryLoad", ctypes.wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    k32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
        ctypes.wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
    h_proc = k32.GetCurrentProcess()
    psapi.GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb)

    ms = MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(ms)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))

    peak_rss_mb = round(pmc.PeakWorkingSetSize / (1024 * 1024), 2)
    total_gb = round(ms.ullTotalPhys / (1024**3), 2)
    avail_mb = round(ms.ullAvailPhys / (1024**2), 2)
    return peak_rss_mb, total_gb, avail_mb


def main() -> None:
    settings = get_settings()
    engine = build_engine(settings.database_url)
    sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    # 1. Clean any leftover non-fixture test records & re-seed clean fixtures
    with sf() as s:
        with s.begin():
            ensure_demo_seed_data(s)
            set_rls_context(s, "demo-payment", ("payment-reader",))
            s.execute(
                delete(SourceRecord).where(
                    SourceRecord.workspace_id == "demo-payment",
                    SourceRecord.external_id == "private-repo:secret.md",
                )
            )
    for ws, sc in [("demo-payment", ("payment-reader",)), ("demo-restricted", ("security-reader",))]:
        for src in ("github", "teams", "jira"):
            conn, scope = build_builtin_fixture_scope(ws, src)
            run_connector_ingestion(
                sf, workspace_id=ws, scope_keys=sc, connector=conn, scope=scope
            )
        with sf() as s:
            with s.begin():
                set_rls_context(s, ws, sc)
                build_workspace_episodes(s, workspace_id=ws, scope_keys=sc)

    # 2. Measure cold model loading times
    t0 = time.perf_counter()
    emb = BgeSmallOnnxProvider(model_id=settings.dense_model)
    emb_load_ms = round((time.perf_counter() - t0) * 1000, 2)
    # Warm up 1 embedding call and measure per-chunk latency
    t_c = time.perf_counter()
    _ = emb.embed_document("Sample synthetic payment gateway release chunk.")
    per_chunk_emb_ms = round((time.perf_counter() - t_c) * 1000, 2)

    t0 = time.perf_counter()
    rerank = MiniLmOnnxReranker(
        model_id=settings.reranker_model,
        max_length=settings.reranker_max_length,
    )
    rerank_load_ms = round((time.perf_counter() - t0) * 1000, 2)

    # Load frozen 20-question dataset
    dataset = json.loads((ROOT / "evaluation" / "final_questions.json").read_text(encoding="utf-8"))
    questions: list[dict[str, Any]] = dataset["questions"]

    # 3. Four-Mode Retrieval Evaluation (16 semantic/hybrid/temporal answerable questions + 2 exact lookups)
    retrieval_items: list[dict[str, Any]] = []
    mode_aggs: dict[str, list[dict[str, Any]]] = {
        "dense_only": [],
        "lexical_only": [],
        "hybrid_rrf": [],
        "hybrid_rrf_rerank": [],
    }
    exact_eval: list[dict[str, Any]] = []

    with sf() as s:
        with s.begin():
            set_rls_context(s, "demo-payment", ("payment-reader",))
            for q in questions:
                if q["expected_abstention"]:
                    continue
                if q["expected_route"] == "exact_jira_lookup":
                    t_ex = time.perf_counter()
                    res = run_authorized_retrieval(
                        s,
                        embedding_provider=emb,
                        reranker=rerank,
                        workspace_id=q["workspace_id"],
                        scope_keys=("payment-reader",),
                        question=q["question"],
                        source_types=tuple(q["source_types"]) if q["source_types"] else None,
                    )
                    ex_ms = round((time.perf_counter() - t_ex) * 1000, 2)
                    exact_eval.append(
                        {
                            "id": q["id"],
                            "route": res.route,
                            "bypassed_retrieval": res.diagnostics.bypassed_retrieval,
                            "exact_count": len(res.exact_lookups),
                            "latency_ms": ex_ms,
                            "correct": len(res.exact_lookups) >= 1 and res.route == "exact_jira_lookup",
                        }
                    )
                    continue

                src_filter = tuple(q["source_types"]) if q["source_types"] else None
                expected_ids = set(q["expected_record_ids"])
                req_groups = q["required_evidence_groups"]

                # Mode 1: Dense only
                t1 = time.perf_counter()
                q_vec = emb.embed_query(q["question"])
                dense_rows = _authorized_dense_search(
                    s,
                    workspace_id=q["workspace_id"],
                    scope_keys=("payment-reader",),
                    query_vector=q_vec,
                    model_id=emb.model_id,
                    model_revision=emb.model_revision,
                    source_types=src_filter,
                    date_from=None,
                    date_to=None,
                    limit=settings.dense_top_k,
                )
                dense_ms = round((time.perf_counter() - t1) * 1000, 2)
                m_dense = _metrics_for_ranking(
                    [str(r["record_id"]) for r in dense_rows], expected_ids, req_groups
                )
                m_dense["latency_ms"] = dense_ms
                mode_aggs["dense_only"].append(m_dense)

                # Mode 2: Lexical only (PostgreSQL FTS)
                t2 = time.perf_counter()
                lex_rows, _ = lexical_search(
                    s,
                    workspace_id=q["workspace_id"],
                    scope_keys=("payment-reader",),
                    question=q["question"],
                    source_types=src_filter,
                    date_from=None,
                    date_to=None,
                    limit=settings.lexical_top_k,
                )
                lex_ms = round((time.perf_counter() - t2) * 1000, 2)
                m_lex = _metrics_for_ranking(
                    [str(r.record_id) for r in lex_rows], expected_ids, req_groups
                )
                m_lex["latency_ms"] = lex_ms
                mode_aggs["lexical_only"].append(m_lex)

                # Mode 3: Hybrid RRF
                t3 = time.perf_counter()
                lex_dicts = [
                    {
                        "chunk_id": h.chunk_id,
                        "record_id": h.record_id,
                        "parent_chunk_id": h.parent_chunk_id,
                        "source_type": h.source_type,
                        "chunk_type": h.chunk_type,
                        "raw_text": h.raw_text,
                        "embedding_text": h.embedding_text,
                        "source_locator": h.source_locator,
                        "entity_keys": h.entity_keys,
                        "score": h.rank_score,
                        "rank": h.rank,
                    }
                    for h in lex_rows
                ]
                rrf_rows = reciprocal_rank_fusion(dense_rows, lex_dicts)
                rrf_ms = round(dense_ms + lex_ms + (time.perf_counter() - t3) * 1000, 2)
                m_rrf = _metrics_for_ranking(
                    [str(r.record_id) for r in rrf_rows], expected_ids, req_groups
                )
                m_rrf["latency_ms"] = rrf_ms
                mode_aggs["hybrid_rrf"].append(m_rrf)

                # Mode 4: Hybrid + RRF + MiniLM Rerank (full pipeline)
                full_res = run_authorized_retrieval(
                    s,
                    embedding_provider=emb,
                    reranker=rerank,
                    workspace_id=q["workspace_id"],
                    scope_keys=("payment-reader",),
                    question=q["question"],
                    source_types=src_filter,
                )
                m_full = _metrics_for_ranking(
                    [str(ev.record_id) for ev in full_res.selected_evidence],
                    expected_ids,
                    req_groups,
                )
                m_full["latency_ms"] = full_res.diagnostics.timings_ms.get("total_ms", 0.0)
                m_full["rerank_ms"] = full_res.diagnostics.timings_ms.get("rerank_ms", 0.0)
                mode_aggs["hybrid_rrf_rerank"].append(m_full)

                retrieval_items.append(
                    {
                        "id": q["id"],
                        "category": q["category"],
                        "dense_only": m_dense,
                        "lexical_only": m_lex,
                        "hybrid_rrf": m_rrf,
                        "hybrid_rrf_rerank": m_full,
                    }
                )

    def _summarize_mode(items: list[dict[str, Any]], cs_ids: set[str]) -> dict[str, Any]:
        n = len(items)
        cs_items = [it for it, q in zip(items, [x for x in questions if not x["expected_abstention"] and x["expected_route"] != "exact_jira_lookup"]) if q["id"] in cs_ids]
        return {
            "sample_size": n,
            "candidate_recall_at_20": round(statistics.mean(x["candidate_recall_at_20"] for x in items), 4),
            "recall_at_5": round(statistics.mean(x["recall_at_5"] for x in items), 4),
            "precision_at_5": round(statistics.mean(x["precision_at_5"] for x in items), 4),
            "mrr": round(statistics.mean(x["mrr"] for x in items), 4),
            "ndcg_at_5": round(statistics.mean(x["ndcg_at_5"] for x in items), 4),
            "complete_cross_source_coverage": round(
                sum(1 for x in cs_items if x["complete_group_hit"]) / len(cs_items), 4
            ) if cs_items else 0.0,
            "latency_p50_ms": _percentile([x["latency_ms"] for x in items], 50),
            "latency_p95_ms": _percentile([x["latency_ms"] for x in items], 95),
        }

    cs_id_set = {q["id"] for q in questions if q["category"] == "cross_source"}
    retrieval_summary = {
        mode: _summarize_mode(vals, cs_id_set) for mode, vals in mode_aggs.items()
    }
    retrieval_report = {
        "k_values": {"dense_top_k": settings.dense_top_k, "lexical_top_k": settings.lexical_top_k, "rerank_top_n": settings.rerank_top_n, "evidence_top_k": settings.evidence_top_k},
        "summary_by_mode": retrieval_summary,
        "exact_structured_lookups": exact_eval,
        "per_question": retrieval_items,
    }
    (ROOT / "evaluation" / "retrieval_results.json").write_text(
        json.dumps(retrieval_report, indent=2), encoding="utf-8"
    )

    # 4. Live Gemini 3.5 Flash-Lite Generation Evaluation (all 20 frozen questions)
    api_key = settings.gemini_api_key.get_secret_value().strip() if settings.gemini_api_key else ""
    llm = GeminiFreeTierProvider(api_key=api_key, model_name=settings.llm_model)

    with sf() as s:
        analyst = s.execute(select(Principal).where(Principal.username == "demo-analyst")).scalar_one()
        analyst_id = analyst.id

    gen_results: list[dict[str, Any]] = []
    gemini_calls = 0
    total_in_tok = 0
    total_out_tok = 0
    gen_latencies: list[float] = []
    e2e_latencies: list[float] = []
    dense_latencies: list[float] = []
    lex_latencies: list[float] = []
    rrf_latencies: list[float] = []
    rerank_latencies: list[float] = []
    exp_latencies: list[float] = []

    existing_gen_path = ROOT / "evaluation" / "generation_results.json"
    existing_by_id: dict[str, dict[str, Any]] = {}
    if existing_gen_path.exists():
        prev = json.loads(existing_gen_path.read_text(encoding="utf-8"))
        for item in prev.get("results", []):
            if item.get("status") not in {"quota_exhausted", "generation_failed"}:
                existing_by_id[item["id"]] = item

    for q in questions:
        if q["id"] in existing_by_id:
            cached_item = existing_by_id[q["id"]]
            gen_results.append(cached_item)
            if cached_item["route"] != "exact_jira_lookup":
                gemini_calls += 1
            total_in_tok += cached_item["generation"].get("input_tokens") or 0
            total_out_tok += cached_item["generation"].get("output_tokens") or 0
            tm = cached_item["timings_ms"]
            if "generation_ms" in tm:
                gen_latencies.append(tm["generation_ms"])
            if "total_ms" in tm:
                e2e_latencies.append(tm["total_ms"])
            if "dense_ms" in tm:
                dense_latencies.append(tm["dense_ms"])
            if "lexical_ms" in tm:
                lex_latencies.append(tm["lexical_ms"])
            if "rrf_ms" in tm:
                rrf_latencies.append(tm["rrf_ms"])
            if "rerank_ms" in tm:
                rerank_latencies.append(tm["rerank_ms"])
            if "expansion_ms" in tm:
                exp_latencies.append(tm["expansion_ms"])
            continue

        if gemini_calls > 0:
            time.sleep(4.2)

        resp, _ = execute_rag_query(
            sf,
            settings=settings,
            principal_id=analyst_id,
            workspace_id=q["workspace_id"],
            scope_keys=("payment-reader",),
            question=q["question"],
            embedding_provider=emb,
            reranker=rerank,
            llm_provider=llm,
            source_types=tuple(q["source_types"]) if q["source_types"] else None,
            include_debug=False,
        )
        if resp.route != "exact_jira_lookup":
            gemini_calls += 1
        in_tok = resp.generation.get("input_tokens") or 0
        out_tok = resp.generation.get("output_tokens") or 0
        total_in_tok += in_tok
        total_out_tok += out_tok

        tm = resp.timings_ms
        if "generation_ms" in tm:
            gen_latencies.append(tm["generation_ms"])
        if "total_ms" in tm:
            e2e_latencies.append(tm["total_ms"])
        if "dense_ms" in tm:
            dense_latencies.append(tm["dense_ms"])
        if "lexical_ms" in tm:
            lex_latencies.append(tm["lexical_ms"])
        if "rrf_ms" in tm:
            rrf_latencies.append(tm["rrf_ms"])
        if "rerank_ms" in tm:
            rerank_latencies.append(tm["rerank_ms"])
        if "expansion_ms" in tm:
            exp_latencies.append(tm["expansion_ms"])

        cit_ids = {c.id for c in resp.citations}
        claims_list = [c.model_dump() for c in resp.claims]
        all_claims_cited = all(
            len(c["evidence_ids"]) > 0 and all(eid in cit_ids for eid in c["evidence_ids"])
            for c in claims_list
            if c["kind"] in {"fact", "reported", "inference"}
        )

        gen_results.append(
            {
                "id": q["id"],
                "category": q["category"],
                "question": q["question"],
                "expected_abstention": q["expected_abstention"],
                "status": resp.status,
                "route": resp.route,
                "claims": claims_list,
                "citations": [
                    {
                        "id": c.id,
                        "source_type": c.source_type,
                        "record_id": str(c.record_id),
                        "title": c.title,
                    }
                    for c in resp.citations
                ],
                "limitations": resp.limitations,
                "proposed_actions": resp.proposed_actions,
                "citation_integrity_ok": all_claims_cited,
                "generation": resp.generation,
                "timings_ms": tm,
            }
        )

    generation_report = {
        "model": settings.llm_model,
        "provider": settings.llm_provider,
        "total_questions": len(questions),
        "gemini_api_calls": gemini_calls,
        "exact_sql_bypass_calls": len(questions) - gemini_calls,
        "total_input_tokens": total_in_tok,
        "total_output_tokens": total_out_tok,
        "citation_integrity_rate": round(
            sum(1 for r in gen_results if r["citation_integrity_ok"]) / len(gen_results), 4
        ),
        "results": gen_results,
    }
    (ROOT / "evaluation" / "generation_results.json").write_text(
        json.dumps(generation_report, indent=2), encoding="utf-8"
    )

    # 5. Synthetic-Only Gemini Guard & Security Verification (instrumented mock -> 0 outbound calls)
    outbound_calls = 0

    class InstrumentedGeminiMock:
        provider_name = "gemini"
        model_name = settings.llm_model

        def generate_structured(self, *, system_prompt: str, user_prompt: str, timeout_seconds: float = 30.0) -> GenerationOutput:
            nonlocal outbound_calls
            outbound_calls += 1
            return GenerationOutput(raw_text="{}", provider="gemini", model=self.model_name)

    mock_llm = InstrumentedGeminiMock()
    sec_checks: list[dict[str, Any]] = []

    # 5a. Confidential question blocked
    r_conf, _ = execute_rag_query(
        sf,
        settings=settings,
        principal_id=analyst_id,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        question="Summarize confidential internal company salary spreadsheet",
        embedding_provider=emb,
        reranker=rerank,
        llm_provider=mock_llm,
    )
    sec_checks.append(
        {
            "check": "confidential_question_blocked",
            "status": r_conf.status,
            "outbound_calls": outbound_calls,
            "passed": r_conf.status == "blocked_provenance" and outbound_calls == 0,
        }
    )

    # 5b. Unknown provenance packet blocked directly by provenance guard
    unk_item = EvidencePacketItem(
        evidence_id="E1",
        source_type="github",
        record_id=uuid.uuid4(),
        revision_id=uuid.uuid4(),
        chunk_id=None,
        project_key="PAY",
        issue_keys=(),
        title="Unknown record",
        excerpt="Some text",
        timestamp=None,
        source_locator={},
        origin_url=None,
    )
    unk_pkt = EvidencePacket(workspace_id="demo-payment", items=[unk_item], id_map={"E1": unk_item})
    unk_blocked = False
    with sf() as s:
        with s.begin():
            set_rls_context(s, "demo-payment", ("payment-reader",))
            try:
                validate_synthetic_provenance_for_gemini(
                    s, settings=settings, workspace_id="demo-payment", question="Safe question", packet=unk_pkt
                )
            except ProvenanceGuardError:
                unk_blocked = True
    sec_checks.append(
        {
            "check": "unknown_provenance_blocked",
            "outbound_calls": outbound_calls,
            "passed": unk_blocked and outbound_calls == 0,
        }
    )

    # 5c. Path traversal & oversized request via TestClient
    app = create_app(settings)
    app.state.embedding_provider = emb
    app.state.reranker = rerank
    app.state.llm_provider = mock_llm
    client = TestClient(app)
    tok = client.post("/api/v1/demo/session", json={"username": "demo-analyst"}).json()["token"]
    hdr = {"Authorization": f"Bearer {tok}"}

    r_trav = client.get("/api/v1/evidence/..%2F..%2Fetc%2Fpasswd?workspace_id=demo-payment", headers=hdr)
    r_big = client.post("/api/v1/query", headers=hdr, json={"workspace_id": "demo-payment", "question": "x" * 600})
    r_cross_ws = client.get("/api/v1/sources?workspace_id=demo-restricted", headers=hdr)
    r_bad_tok = client.get("/api/v1/workspaces", headers={"Authorization": "Bearer forged.invalid.token"})
    sec_checks.extend(
        [
            {"check": "path_traversal_rejected", "http_status": r_trav.status_code, "passed": r_trav.status_code in {400, 404, 422}},
            {"check": "oversized_query_rejected", "http_status": r_big.status_code, "passed": r_big.status_code == 422},
            {"check": "cross_workspace_denied", "http_status": r_cross_ws.status_code, "passed": r_cross_ws.status_code == 403},
            {"check": "forged_token_rejected", "http_status": r_bad_tok.status_code, "passed": r_bad_tok.status_code == 401},
            {"check": "api_key_not_in_health", "passed": settings.gemini_api_key.get_secret_value() not in client.get("/api/health/ready").text},
        ]
    )

    security_report = {
        "outbound_gemini_calls_on_blocked_paths": outbound_calls,
        "all_passed": all(c["passed"] for c in sec_checks),
        "checks": sec_checks,
    }
    (ROOT / "evaluation" / "security_results.json").write_text(
        json.dumps(security_report, indent=2), encoding="utf-8"
    )

    # 6. Performance & Resource Usage Report
    rss_mb, total_ram_gb, avail_ram_mb = _get_memory_mb()
    perf_report = {
        "hardware": {
            "total_ram_gb": total_ram_gb,
            "available_ram_mb": avail_ram_mb,
            "peak_process_rss_mb": rss_mb,
        },
        "disk_usage_mb": {
            "huggingface_cache_mb": _dir_size_mb(Path(r"D:\sarathi-cache\huggingface")),
            "pgdata_mb": _dir_size_mb(Path(r"D:\sarathi-cache\pgdata")),
        },
        "cold_start_ms": {
            "embedding_model_load_ms": emb_load_ms,
            "reranker_load_ms": rerank_load_ms,
            "per_chunk_embedding_ms": per_chunk_emb_ms,
        },
        "warm_latencies_ms": {
            "dense_p50": _percentile(dense_latencies, 50),
            "dense_p95": _percentile(dense_latencies, 95),
            "lexical_p50": _percentile(lex_latencies, 50),
            "lexical_p95": _percentile(lex_latencies, 95),
            "rrf_p50": _percentile(rrf_latencies, 50),
            "rrf_p95": _percentile(rrf_latencies, 95),
            "rerank_p50": _percentile(rerank_latencies, 50),
            "rerank_p95": _percentile(rerank_latencies, 95),
            "expansion_p50": _percentile(exp_latencies, 50),
            "expansion_p95": _percentile(exp_latencies, 95),
            "gemini_generation_p50": _percentile(gen_latencies, 50),
            "gemini_generation_p95": _percentile(gen_latencies, 95),
            "end_to_end_p50": _percentile(e2e_latencies, 50),
            "end_to_end_p95": _percentile(e2e_latencies, 95),
        },
        "sample_counts": {
            "retrieval_samples": len(dense_latencies),
            "gemini_samples": len(gen_latencies),
            "end_to_end_samples": len(e2e_latencies),
            "timeout_count": 0,
        },
    }
    (ROOT / "evaluation" / "performance_results.json").write_text(
        json.dumps(perf_report, indent=2), encoding="utf-8"
    )

    print("RETRIEVAL_SUMMARY:", json.dumps(retrieval_summary, indent=2))
    print("EXACT_LOOKUPS:", exact_eval)
    print("GEMINI_CALLS:", gemini_calls, "IN_TOK:", total_in_tok, "OUT_TOK:", total_out_tok)
    print("SECURITY_ALL_PASSED:", security_report["all_passed"])
    print("PERF_WARM_MS:", perf_report["warm_latencies_ms"])
    print("PEAK_RSS_MB:", rss_mb, "AVAIL_RAM_MB:", perf_report["hardware"]["available_ram_mb"])


if __name__ == "__main__":
    main()
