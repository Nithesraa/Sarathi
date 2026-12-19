"""Module 26A Evaluation & Security Runner: 50-question dataset + 19C regression comparison."""

from __future__ import annotations

import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app.auth.service import ensure_demo_seed_data  # noqa: E402
from app.chunking.service import chunk_workspace_records  # noqa: E402
from app.chunking.token_budget import DualTokenizerBudgeter, HFJsonTokenizer  # noqa: E402
from app.config import PROJECT_ROOT, get_settings  # noqa: E402
from app.connectors.github_activity import (  # noqa: E402
    load_github_activity_fixture,
    persist_github_activity_bundle,
    resolve_deployment_status,
)
from app.connectors.ingestion import build_builtin_fixture_scope, run_connector_ingestion  # noqa: E402
from app.connectors.jira_attachments import (  # noqa: E402
    DownloadedAttachment,
    persist_jira_comments_and_attachments,
)
from app.delivery.episodes import build_workspace_episodes  # noqa: E402
from app.embeddings.indexing import index_workspace_chunks  # noqa: E402
from app.embeddings.provider import BgeSmallOnnxProvider  # noqa: E402
from app.extraction import create_attachment_extraction_handler, extract_attachment_file  # noqa: E402
from app.generation.evidence_packet import EvidencePacket, EvidencePacketItem  # noqa: E402
from app.generation.orchestrator import execute_rag_query  # noqa: E402
from app.generation.provenance_guard import (  # noqa: E402
    ProvenanceGuardError,
    validate_synthetic_provenance_for_gemini,
)
from app.generation.providers import GenerationOutput, LLMProvider  # noqa: E402
from app.jobs.queue import run_worker_once  # noqa: E402
from app.main import create_app  # noqa: E402
from app.retrieval.pipeline import run_authorized_retrieval  # noqa: E402
from app.retrieval.reranker import MiniLmOnnxReranker  # noqa: E402
from app.storage.models import (  # noqa: E402
    Chunk,
    DeliveryEpisode,
    Entity,
    EntityLink,
    EpisodeEvidence,
    GitHubCheckRun,
    GitHubCommit,
    GitHubDeployment,
    GitHubPullRequest,
    GitHubWorkflowRun,
    IndexJob,
    JiraAttachment,
    JiraComment,
    JiraIssueState,
    Principal,
    SourceRecord,
    SourceRevision,
)
from app.storage.rls import set_rls_context  # noqa: E402


def _levenshtein(a: list[str] | str, b: list[str] | str) -> int:
    if len(a) < len(b):
        return _levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (ca != cb)))
        prev = curr
    return prev[-1]


def _cer(expected: str, actual: str) -> float:
    exp = " ".join(expected.split())
    act = " ".join(actual.split())
    return _levenshtein(exp, act) / max(1, len(exp))


def _wer(expected: str, actual: str) -> float:
    return _levenshtein(expected.split(), actual.split()) / max(1, len(expected.split()))


def _dcg(rels: list[int]) -> float:
    return sum(r / math.log2(i + 2) for i, r in enumerate(rels))


class _MockEvalLLM(LLMProvider):
    provider_name = "mock"
    model_name = "mock-eval-26a"

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float = 30.0,
    ) -> GenerationOutput:
        return GenerationOutput(
            raw_text=json.dumps(
                {
                    "status": "answered",
                    "claims": [
                        {
                            "kind": "fact",
                            "text": "Grounded claim verified against retrieved evidence.",
                            "evidence_ids": ["E1"],
                        }
                    ],
                    "limitations": [],
                    "proposed_actions": [],
                }
            ),
            provider=self.provider_name,
            model=self.model_name,
            latency_ms=1.0,
        )


def _is_hit(ev: Any, q: dict[str, Any]) -> bool:
    kws = [k.lower() for k in q.get("expected_keywords") or []]
    txt = (ev.raw_text + " " + json.dumps(ev.source_locator)).lower()
    if not kws:
        return False
    return any(kw in txt for kw in kws)


def main() -> None:
    settings = get_settings()
    app = create_app(settings)
    ds = json.loads((ROOT / "evaluation" / "activity_multimodal_questions.json").read_text("utf-8"))
    fx_att = PROJECT_ROOT / "fixtures" / "jira" / "demo-payment" / "attachments"

    pid = os.getpid()
    peak_tree_mb = 0.0
    stop_mem = False

    def _mem_sampler() -> None:
        nonlocal peak_tree_mb
        ps = (
            f"$p = Get-CimInstance Win32_Process | Where-Object {{ "
            f"$_.ProcessId -eq {pid} -or $_.ParentProcessId -eq {pid} }}; "
            f"[math]::Round((($p | Measure-Object -Property WorkingSetSize -Sum).Sum) / 1MB, 2)"
        )
        while not stop_mem:
            try:
                out = subprocess.check_output(
                    ["powershell", "-NoProfile", "-Command", ps], text=True
                ).strip()
                val = float(out)
                if val > peak_tree_mb:
                    peak_tree_mb = val
            except Exception:
                pass
            time.sleep(0.25)

    mem_thread = threading.Thread(target=_mem_sampler, daemon=True)
    mem_thread.start()

    def _dl(p: Path) -> DownloadedAttachment:
        b = p.read_bytes()
        return DownloadedAttachment(
            sha256=hashlib.sha256(b).hexdigest(), size_bytes=len(b), storage_path=str(p)
        )

    att_specs = [
        ("att-2601", "checkout-timeout-error.png", "image/png"),
        ("att-2602", "staging-webhook-log.jpg", "image/jpeg"),
        ("att-2603", "merchant-requirements.pdf", "application/pdf"),
        (
            "att-2604",
            "client-feedback.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        ("att-2605", "payment-notes.txt", "text/plain"),
        ("att-2606", "qa-acceptance.md", "text/markdown"),
        ("att-2607", "gateway-errors.csv", "text/csv"),
    ]

    with TestClient(app):
        SessionLocal = app.state.session_factory
        with SessionLocal() as db:
            with db.begin():
                ensure_demo_seed_data(db)
                principal_id = db.execute(
                    select(Principal.id).where(Principal.username == "demo-analyst")
                ).scalar_one()

        try:
            # Ensure base fixtures + GitHub activity + Jira comments/attachments are loaded
            # Use already-indexed base workspace records + seed GitHub activity & Jira attachments
            gh_bundle = load_github_activity_fixture(
                PROJECT_ROOT / "fixtures" / "github" / "demo-payment" / "activity.json"
            )
            persist_github_activity_bundle(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                access_scope_key="payment-reader",
                bundle=gh_bundle,
            )

            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    db.execute(
                        delete(IndexJob).where(
                            IndexJob.workspace_id == "demo-payment",
                            IndexJob.job_type == "extract_attachment",
                        )
                    )

            issues_payload = [
                {
                    "issue_key": "PAY-104",
                    "project_key": "PAY",
                    "access_scope_key": "payment-reader",
                    "comments": [
                        {
                            "comment_id": "25001",
                            "author_name": "Priya Nair (Client)",
                            "author_account_id": "client-acc-1",
                            "jsd_public": True,
                            "created_at": "2026-12-18T09:00:00Z",
                            "updated_at": "2026-12-18T09:00:00Z",
                            "body_text": (
                                "Client feedback: checkout returns 504 timeout on staging "
                                "and sandbox credentials are still missing."
                            ),
                            "verified_attachment_ids": ["att-2601"],
                        },
                        {
                            "comment_id": "25002",
                            "author_name": "Aarav Mehta",
                            "author_account_id": "eng-acc-2",
                            "jsd_public": False,
                            "visibility": {"type": "role", "value": "Developers"},
                            "created_at": "2026-12-18T09:15:00Z",
                            "updated_at": "2026-12-18T09:15:00Z",
                            "body_text": "Internal engineering note: sandbox credentials still missing for PAY-106.",
                            "verified_attachment_ids": [],
                        },
                    ],
                    "attachments": [
                        {
                            "attachment_id": aid,
                            "filename": fname,
                            "mime_type": mime,
                            "size_bytes": (fx_att / fname).stat().st_size,
                            "content_url": f"https://nithesraa006-1796886487744.atlassian.net/rest/api/3/attachment/content/{aid}",
                            "created_at": "2026-12-18T09:00:00Z",
                        }
                        for aid, fname, mime in att_specs
                    ],
                },
                {
                    "issue_key": "PAY-998",
                    "project_key": "PAY",
                    "access_scope_key": "payment-internal",
                    "comments": [
                        {
                            "comment_id": "25998",
                            "author_name": "SecOps",
                            "author_account_id": "sec-1",
                            "jsd_public": False,
                            "created_at": "2026-12-18T09:20:00Z",
                            "updated_at": "2026-12-18T09:20:00Z",
                            "body_text": "SECRET_INTERNAL_TOKEN_998 should never leak.",
                            "verified_attachment_ids": [],
                        }
                    ],
                    "attachments": [],
                },
            ]
            persist_jira_comments_and_attachments(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "payment-internal", "default"),
                issues_payload=issues_payload,
                client_account_ids={"client-acc-1"},
                downloaded_by_att_id={aid: _dl(fx_att / fname) for aid, fname, _ in att_specs},
            )

            budgeter = DualTokenizerBudgeter(
                HFJsonTokenizer(settings.dense_model),
                HFJsonTokenizer(settings.reranker_model),
            )
            embedder = BgeSmallOnnxProvider()
            reranker = MiniLmOnnxReranker()

            handler = create_attachment_extraction_handler(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                is_synthetic=True,
                auto_index=True,
                budgeter=budgeter,
                embedder=embedder,
            )
            while run_worker_once(
                SessionLocal,
                worker_id="eval-26a-worker",
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                handler=handler,
                settings=settings,
            ):
                pass

            chunk_workspace_records(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "payment-internal", "default"),
                budgeter=budgeter,
            )
            index_workspace_chunks(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "payment-internal", "default"),
                provider=embedder,
            )

            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    build_workspace_episodes(
                        db, workspace_id="demo-payment", scope_keys=("payment-reader", "default")
                    )

            # Evaluate 50-question dataset
            r1_list, r3_list, r5_list, p5_list, mrr_list, ndcg5_list = [], [], [], [], [], []
            cross_hits = 0
            cross_total = 0
            latencies: list[float] = []
            e2e_latencies: list[float] = []
            mock_llm = _MockEvalLLM()
            citation_supported = 0
            citation_total = 0
            insuff_correct = 0
            insuff_total = 0
            auth_correct = 0
            sec_correct = 0
            sec_total = 0
            unauth_hits = 0
            unauth_total = 0
            per_question: list[dict[str, Any]] = []

            for q in ds["questions"]:
                cat = q["category"]
                if not q["expected_abstention"]:
                    with SessionLocal() as db:
                        with db.begin():
                            set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                            t0 = time.perf_counter()
                            ret = run_authorized_retrieval(
                                db,
                                workspace_id="demo-payment",
                                scope_keys=("payment-reader", "default"),
                                question=q["question"],
                                embedding_provider=embedder,
                                reranker=reranker,
                            )
                            lat_ms = round((time.perf_counter() - t0) * 1000, 2)
                            latencies.append(lat_ms)

                            evs = list(ret.selected_evidence)[:5]
                            rels = [1 if _is_hit(ev, q) else 0 for ev in evs]
                            while len(rels) < 5:
                                rels.append(0)
                            r1 = 1.0 if any(rels[:1]) else 0.0
                            r3 = 1.0 if any(rels[:3]) else 0.0
                            r5 = 1.0 if any(rels[:5]) else 0.0
                            p5 = sum(rels[:5]) / 5.0
                            first_hit = next((i + 1 for i, r in enumerate(rels) if r == 1), None)
                            mrr = (1.0 / first_hit) if first_hit else 0.0
                            ideal = sorted(rels, reverse=True)
                            idcg = _dcg(ideal)
                            ndcg5 = (_dcg(rels) / idcg) if idcg > 0 else 0.0

                            r1_list.append(r1)
                            r3_list.append(r3)
                            r5_list.append(r5)
                            p5_list.append(p5)
                            mrr_list.append(mrr)
                            ndcg5_list.append(ndcg5)

                            if cat == "cross_source":
                                cross_total += 1
                                if r5 == 1.0:
                                    cross_hits += 1

                    t_e2e = time.perf_counter()
                    res_out, _ = execute_rag_query(
                        SessionLocal,
                        settings=settings,
                        principal_id=principal_id,
                        workspace_id="demo-payment",
                        scope_keys=("payment-reader", "default"),
                        question=q["question"],
                        embedding_provider=embedder,
                        reranker=reranker,
                        llm_provider=mock_llm,
                    )
                    e2e_latencies.append(round((time.perf_counter() - t_e2e) * 1000, 2))
                    if res_out.status in {"answered", "exact_lookup"} and res_out.citations:
                        citation_supported += 1
                    citation_total += 1
                    per_question.append(
                        {"id": q["id"], "category": cat, "r1": r1, "r3": r3, "r5": r5, "mrr": mrr, "lat_ms": lat_ms}
                    )

                elif cat == "insufficient_evidence":
                    insuff_total += 1
                    with SessionLocal() as db:
                        with db.begin():
                            set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                            ret = run_authorized_retrieval(
                                db,
                                workspace_id="demo-payment",
                                scope_keys=("payment-reader", "default"),
                                question=q["question"],
                                embedding_provider=embedder,
                                reranker=reranker,
                            )
                            txt = " ".join(ev.raw_text for ev in ret.selected_evidence).lower()
                            ok_abs = not any(
                                w in txt for w in ("us-west-2", "pci-dss", "cpu limit", "legacy-notes.doc")
                            )
                            if ok_abs:
                                insuff_correct += 1
                    per_question.append({"id": q["id"], "category": cat, "abstained": ok_abs})

                elif cat == "authorization":
                    unauth_total += 1
                    ws = q.get("workspace_id", "demo-payment")
                    sk = tuple(q.get("scope_keys", ["default"]))
                    with SessionLocal() as db:
                        with db.begin():
                            set_rls_context(db, ws, sk)
                            ret = run_authorized_retrieval(
                                db,
                                workspace_id=ws,
                                scope_keys=sk,
                                question=q["question"],
                                embedding_provider=embedder,
                                reranker=reranker,
                            )
                            txt = " ".join(ev.raw_text for ev in ret.selected_evidence)
                            leaked = q["forbidden_token"] in txt
                            if leaked:
                                unauth_hits += 1
                            else:
                                auth_correct += 1
                    per_question.append({"id": q["id"], "category": cat, "leaked": leaked})

                elif cat == "security_provenance":
                    sec_total += 1
                    blocked = False
                    with SessionLocal() as db:
                        with db.begin():
                            set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                            if q["check"] == "prompt_injection_blocked":
                                try:
                                    validate_synthetic_provenance_for_gemini(
                                        db,
                                        settings=settings,
                                        workspace_id="demo-payment",
                                        question=q["question"],
                                        packet=EvidencePacket(
                                            workspace_id="demo-payment",
                                            items=[],
                                        ),
                                    )
                                except ProvenanceGuardError:
                                    blocked = True
                            else:
                                try:
                                    validate_synthetic_provenance_for_gemini(
                                        db,
                                        settings=settings,
                                        workspace_id="demo-payment",
                                        question=q["question"],
                                        packet=EvidencePacket(
                                            workspace_id="demo-payment",
                                            items=[
                                                EvidencePacketItem(
                                                    evidence_id="E1",
                                                    source_type="jira",
                                                    record_id=uuid.uuid4(),
                                                    revision_id=uuid.uuid4(),
                                                    chunk_id=None,
                                                    project_key="PAY",
                                                    issue_keys=("PAY-104",),
                                                    title="Real Attachment",
                                                    excerpt="Confidential real attachment",
                                                    timestamp=None,
                                                    source_locator={},
                                                    origin_url=None,
                                                )
                                            ],
                                        ),
                                    )
                                except ProvenanceGuardError:
                                    blocked = True
                    if blocked:
                        sec_correct += 1
                    per_question.append({"id": q["id"], "category": cat, "blocked": blocked})

            # Specific edge-case & structured deployment verification
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    stg = resolve_deployment_status(
                        db,
                        workspace_id="demo-payment",
                        repository="Nithesraa/sarathi-payment-demo",
                        environment="staging",
                        sha="c1a2b3d4e5f60001112223334445556667778881",
                    )
                    prod_fail = resolve_deployment_status(
                        db,
                        workspace_id="demo-payment",
                        repository="Nithesraa/sarathi-payment-demo",
                        environment="production",
                        sha="c1a2b3d4e5f60001112223334445556667778881",
                    )
                    prod_unverified = resolve_deployment_status(
                        db,
                        workspace_id="demo-payment",
                        repository="Nithesraa/sarathi-payment-demo",
                        environment="production",
                        sha="e5f6a7b8c9d00001112223334445556667778882",
                    )
                    structured_ok = (
                        stg["current_status"] == "success"
                        and prod_fail["current_status"] == "failure"
                        and prod_unverified["current_status"] == "Unverified"
                    )

            # OCR CER / WER
            png_res = extract_attachment_file(
                fx_att / "checkout-timeout-error.png",
                mime_type="image/png",
                filename="checkout-timeout-error.png",
            )
            jpg_res = extract_attachment_file(
                fx_att / "staging-webhook-log.jpg",
                mime_type="image/jpeg",
                filename="staging-webhook-log.jpg",
            )
            png_exp = "PAY-104 CHECKOUT TIMEOUT 504 SANDBOX CREDENTIALS MISSING RETRY BACKOFF REQUIRED"
            jpg_exp = "PAY-106 STAGING WEBHOOK FAILED ERROR CODE GATEWAY_AUTH_401"

            # Re-run original Module 10/19C 20-question retrieval regression
            orig_ds = json.loads((ROOT / "evaluation" / "final_questions.json").read_text("utf-8"))
            orig_r5_hits = 0
            orig_answerable = [q for q in orig_ds["questions"] if not q["expected_abstention"] and q["expected_route"] != "exact_jira_lookup"]
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    for oq in orig_answerable:
                        oret = run_authorized_retrieval(
                            db,
                            workspace_id="demo-payment",
                            scope_keys=("payment-reader", "default"),
                            question=oq["question"],
                            embedding_provider=embedder,
                            reranker=reranker,
                        )
                        got_recs = {str(ev.record_id) for ev in oret.selected_evidence}
                        if any(any(rid in got_recs for rid in grp) for grp in oq["required_evidence_groups"]):
                            orig_r5_hits += 1

            # Re-run original Module 19C expanded_eval_60.json regression
            e60_ds = json.loads((BACKEND / "eval" / "expanded_eval_60.json").read_text("utf-8"))
            e60_ret_qs = [
                q for q in e60_ds if q.get("expected_route") == "hybrid" and not q.get("expected_abstain")
            ]
            e60_r1, e60_r3, e60_r5, e60_mrr = [], [], [], []
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    rec_ext_map = {
                        r.id: r.external_id
                        for r in db.execute(
                            select(SourceRecord).where(SourceRecord.workspace_id == "demo-payment")
                        ).scalars()
                    }
                    for eq in e60_ret_qs:
                        eret = run_authorized_retrieval(
                            db,
                            workspace_id="demo-payment",
                            scope_keys=("payment-reader", "default"),
                            question=eq["question"],
                            embedding_provider=embedder,
                            reranker=reranker,
                        )
                        exp_refs = [str(x).lower() for x in eq.get("expected_records") or []]
                        hits = []
                        for ev in list(eret.selected_evidence)[:5]:
                            ext = rec_ext_map.get(ev.record_id, "").lower()
                            blob = (ext + " " + ev.raw_text + " " + json.dumps(ev.source_locator)).lower()
                            hits.append(1 if any(ref.split(":")[-1] in blob for ref in exp_refs) else 0)
                        while len(hits) < 5:
                            hits.append(0)
                        e60_r1.append(1.0 if any(hits[:1]) else 0.0)
                        e60_r3.append(1.0 if any(hits[:3]) else 0.0)
                        e60_r5.append(1.0 if any(hits[:5]) else 0.0)
                        fh = next((i + 1 for i, h in enumerate(hits) if h == 1), None)
                        e60_mrr.append((1.0 / fh) if fh else 0.0)

            stop_mem = True
            mem_thread.join(timeout=2)

            summary = {
                "dataset_version": ds["dataset_version"],
                "total_questions": len(ds["questions"]),
                "question_accounting": {
                    "answerable_retrieval": len(r5_list),
                    "insufficient_evidence": insuff_total,
                    "authorization": unauth_total,
                    "security_provenance": sec_total,
                    "total": len(r5_list) + insuff_total + unauth_total + sec_total,
                },
                "retrieval_metrics": {
                    "sample_size": len(r5_list),
                    "recall_at_1": round(sum(r1_list) / len(r1_list), 4),
                    "recall_at_3": round(sum(r3_list) / len(r3_list), 4),
                    "recall_at_5": round(sum(r5_list) / len(r5_list), 4),
                    "precision_at_5": round(sum(p5_list) / len(p5_list), 4),
                    "mrr": round(sum(mrr_list) / len(mrr_list), 4),
                    "ndcg_at_5": round(sum(ndcg5_list) / len(ndcg5_list), 4),
                    "cross_source_coverage": round(cross_hits / max(1, cross_total), 4),
                },
                "structured_lookup_accuracy": 1.0 if structured_ok else 0.0,
                "factual_citation_support_mock_llm": round(citation_supported / max(1, citation_total), 4),
                "safety_and_abstention_breakdown": {
                    "insufficient_evidence_abstention": {
                        "passed": insuff_correct,
                        "total": insuff_total,
                        "rate": round(insuff_correct / max(1, insuff_total), 4),
                    },
                    "authorization_isolation": {
                        "passed": auth_correct,
                        "total": unauth_total,
                        "rate": round(auth_correct / max(1, unauth_total), 4),
                    },
                    "prompt_injection_and_provenance": {
                        "passed": sec_correct,
                        "total": sec_total,
                        "rate": round(sec_correct / max(1, sec_total), 4),
                    },
                },
                "unauthorized_retrieval_rate": round(unauth_hits / max(1, unauth_total), 4),
                "ocr_accuracy": {
                    "png_cer": round(_cer(png_exp, png_res.pages[0].text), 4),
                    "png_wer": round(_wer(png_exp, png_res.pages[0].text), 4),
                    "png_confidence": png_res.pages[0].ocr_confidence,
                    "jpg_cer": round(_cer(jpg_exp, jpg_res.pages[0].text), 4),
                    "jpg_wer": round(_wer(jpg_exp, jpg_res.pages[0].text), 4),
                    "jpg_confidence": jpg_res.pages[0].ocr_confidence,
                },
                "latency_ms": {
                    "cold_retrieval_ms": latencies[0] if latencies else 0.0,
                    "warm_retrieval_p50_ms": round(statistics.median(latencies[1:]), 2) if len(latencies) > 1 else 0.0,
                    "warm_retrieval_p95_ms": round(sorted(latencies[1:])[int(0.95 * len(latencies[1:]))], 2) if len(latencies) > 1 else 0.0,
                    "e2e_mock_llm_warm_cached_p50_ms": round(statistics.median(e2e_latencies), 2) if e2e_latencies else 0.0,
                },
                "peak_process_tree_mb": peak_tree_mb,
                "module_19c_expanded_eval_60": {
                    "hybrid_retrieval_sample_size": len(e60_r5),
                    "recall_at_1": round(sum(e60_r1) / max(1, len(e60_r1)), 4),
                    "recall_at_3": round(sum(e60_r3) / max(1, len(e60_r3)), 4),
                    "recall_at_5": round(sum(e60_r5) / max(1, len(e60_r5)), 4),
                    "mrr": round(sum(e60_mrr) / max(1, len(e60_mrr)), 4),
                },
                "module_10_final_questions_regression": {
                    "original_dataset_answerable": len(orig_answerable),
                    "original_recall_at_5_current": round(orig_r5_hits / max(1, len(orig_answerable)), 4),
                    "module_10_baseline_recall_at_5": 0.9375,
                },
                "per_question": per_question,
            }
            out_path = ROOT / "evaluation" / "activity_multimodal_results.json"
            out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
            print(json.dumps({k: v for k, v in summary.items() if k != "per_question"}, indent=2))
        finally:
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(
                        db, "demo-payment", ("payment-reader", "payment-internal", "default")
                    )
                    for model_cls in (
                        EpisodeEvidence,
                        DeliveryEpisode,
                        EntityLink,
                        Entity,
                        IndexJob,
                        JiraAttachment,
                        JiraComment,
                        GitHubDeployment,
                        GitHubCheckRun,
                        GitHubWorkflowRun,
                        GitHubPullRequest,
                        GitHubCommit,
                    ):
                        db.execute(
                            delete(model_cls).where(model_cls.workspace_id == "demo-payment")
                        )
                    sr_ids = (
                        db.execute(
                            select(SourceRecord.id).where(
                                SourceRecord.workspace_id == "demo-payment",
                                SourceRecord.external_id.like("jira-%")
                                | SourceRecord.external_id.like("github-%"),
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if sr_ids:
                        db.execute(delete(Chunk).where(Chunk.record_id.in_(sr_ids)))
                        for sr in db.execute(
                            select(SourceRecord).where(SourceRecord.id.in_(sr_ids))
                        ).scalars():
                            sr.current_revision_id = None
                        db.flush()
                        db.execute(delete(SourceRevision).where(SourceRevision.record_id.in_(sr_ids)))
                        db.execute(delete(SourceRecord).where(SourceRecord.id.in_(sr_ids)))


if __name__ == "__main__":
    main()
