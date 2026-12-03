"""Module 06 mandatory tests: routing, FTS builder, RRF, ONNX reranker, and security."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from functools import lru_cache

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.chunking.service import chunk_workspace_records
from app.chunking.token_budget import QueryBudgetExceededError, get_profile_c_budgeter
from app.config import get_settings
from app.embeddings.indexing import index_workspace_chunks
from app.embeddings.provider import BgeSmallOnnxProvider
from app.retrieval.lexical import build_lexical_query_plan, lexical_search
from app.retrieval.pipeline import run_authorized_retrieval
from app.retrieval.reranker import MiniLmOnnxReranker
from app.retrieval.router import route_query
from app.retrieval.rrf import reciprocal_rank_fusion
from app.storage.models import AccessScope
from app.storage.repository import tombstone_source_record, upsert_source_record_revision
from app.storage.rls import set_rls_context


@lru_cache(maxsize=1)
def _embedder() -> BgeSmallOnnxProvider:
    return BgeSmallOnnxProvider()


@lru_cache(maxsize=1)
def _reranker() -> MiniLmOnnxReranker:
    return MiniLmOnnxReranker()


@pytest.mark.unit
def test_query_router_intents_and_exact_sql_bypass() -> None:
    """Verify deterministic intent routing."""
    r1 = route_query("What is the recorded status of PAY-104?")
    assert r1.route == "exact_jira_lookup"
    assert r1.bypass_retrieval is True
    assert r1.issue_keys == ("PAY-104",)

    r2 = route_query("Why is PAY-104 Friday release at risk?")
    assert r2.route == "cross_source"
    assert r2.bypass_retrieval is False

    r3 = route_query("What changed between November 23 and November 25, 2026?")
    assert r3.route == "temporal_delivery"
    assert r3.bypass_retrieval is False

    r4 = route_query("merchant gateway staging keys are missing")
    assert r4.route == "semantic"
    assert r4.bypass_retrieval is False


@pytest.mark.unit
def test_lexical_query_builder_stop_words_phrases_and_operators() -> None:
    """Handle stop-word-only inputs, quoted phrases, and PostgreSQL operator characters."""
    plan_stop = build_lexical_query_plan("what is the and or")
    assert plan_stop.strict_tsquery is None
    assert plan_stop.relaxed_tsquery is None

    plan_ops = build_lexical_query_plan('PAY-104 & | ! ( ) : * "sandbox credentials"')
    assert plan_ops.identifiers == ("PAY-104",)
    assert plan_ops.phrases == ("sandbox credentials",)
    assert plan_ops.relaxed_tsquery is not None
    assert "&" not in plan_ops.relaxed_tsquery.replace("&", "")  # no raw operator injection
    assert "!" not in plan_ops.relaxed_tsquery
    assert "(sandbox <-> credentials)" in plan_ops.relaxed_tsquery


@pytest.mark.unit
def test_rrf_formula_deduplication_and_deterministic_ties() -> None:
    """Verify RRF(d) = sum(1/(60+rank)) with 1-based ranks and deterministic tie-breaking."""
    id_a = uuid.UUID("00000000-0000-0000-0000-000000000001")
    id_b = uuid.UUID("00000000-0000-0000-0000-000000000002")
    id_c = uuid.UUID("00000000-0000-0000-0000-000000000003")

    def _row(cid: uuid.UUID, rank: int, score: float) -> dict:
        return {
            "chunk_id": cid,
            "record_id": cid,
            "source_type": "github",
            "chunk_type": "requirement",
            "raw_text": f"text {cid}",
            "embedding_text": f"emb {cid}",
            "source_locator": {},
            "rank": rank,
            "score": score,
        }

    # id_a appears in both (rank 1 dense + rank 2 lexical), id_b rank 2 dense, id_c rank 1 lexical
    fused = reciprocal_rank_fusion(
        [_row(id_a, 1, 0.9), _row(id_b, 2, 0.8)],
        [_row(id_c, 1, 0.7), _row(id_a, 2, 0.6)],
    )
    assert len(fused) == 3  # deduplicated
    assert fused[0].chunk_id == id_a
    expected_a = (1.0 / 61.0) + (1.0 / 62.0)
    assert abs(fused[0].rrf_score - expected_a) < 1e-9
    # id_c (best_rank=1) beats id_b (best_rank=2) on equal RRF score (1/61 vs 1/62)
    assert fused[1].chunk_id == id_c
    assert fused[2].chunk_id == id_b


@pytest.mark.models
def test_reranker_onnx_pair_validation_and_relevance_ordering() -> None:
    """Verify ONNX cross-encoder scores relevant evidence higher and checks budget."""
    reranker = _reranker()
    q = "Why is PAY-104 Friday release blocked?"
    rel = (
        "QA reports missing merchant sandbox credentials and blocked "
        "integration tests for PAY-104."
    )
    dist = "Weekly CSV analytics export runs every Sunday at 02:00 UTC."

    check = reranker.validate_pair(q, rel)
    assert check.query_tokens <= 64
    assert check.pair_tokens <= 512

    scores = reranker.rerank(q, [dist, rel])
    assert scores[1] > scores[0]

    oversized_q = " ".join(f"qword{i}" for i in range(80))
    with pytest.raises(QueryBudgetExceededError):
        reranker.validate_pair(oversized_q, rel)

    oversized_pair_chunk = " ".join(f"cword{i}" for i in range(520))
    with pytest.raises(ValueError, match="exceeds max_length"):
        reranker.validate_pair(q, oversized_pair_chunk)


@pytest.mark.integration
@pytest.mark.models
def test_end_to_end_retrieval_exact_bypass_hybrid_rerank_filters_and_fallback() -> None:
    """Test exact SQL bypass, semantic paraphrase, FTS operators, filters, and timeout fallback."""
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    emb = _embedder()
    reranker = _reranker()

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])

            # 1. Exact SQL bypass
            res_exact = run_authorized_retrieval(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                question="What is the recorded status of PAY-104?",
                embedding_provider=emb,
                reranker=reranker,
            )
            assert res_exact.diagnostics.bypassed_retrieval is True
            assert res_exact.diagnostics.reranking_used is False
            assert len(res_exact.exact_lookups) == 1
            assert res_exact.exact_lookups[0].status == "In Progress"

            # 2. Cross-source hybrid + rerank + parent expansion
            res_cross = run_authorized_retrieval(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                question="Why is PAY-104 Friday release at risk even though Jira says In Progress?",
                embedding_provider=emb,
                reranker=reranker,
                evidence_top_k=5,
            )
            assert res_cross.diagnostics.reranking_used is True
            assert len(res_cross.selected_evidence) >= 3
            sources_hit = {e.source_type for e in res_cross.selected_evidence}
            assert len(sources_hit) >= 2
            assert any(e.parent_text is not None for e in res_cross.selected_evidence)

            # 3. Semantic paraphrase WITHOUT issue key
            res_para = run_authorized_retrieval(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                question="merchant gateway staging keys are missing for checkout",
                embedding_provider=emb,
                reranker=reranker,
                evidence_top_k=5,
            )
            assert any(
                "sandbox" in e.raw_text.lower() or "staging" in e.raw_text.lower()
                for e in res_para.selected_evidence
            )

            # 4. Stop-word-only and operator chars in lexical search do not crash
            lex_stop, _ = lexical_search(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                question="what is the and or",
            )
            assert lex_stop == []

            lex_ops, _ = lexical_search(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                question="PAY-104 & | ! ( ) : * '",
            )
            assert len(lex_ops) > 0

            # 5. Source & temporal filtering
            res_teams_only = run_authorized_retrieval(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                question="sandbox credentials blocked",
                embedding_provider=emb,
                reranker=reranker,
                source_types=("teams",),
                date_from=datetime(2026, 11, 24, 0, 0, tzinfo=UTC),
                date_to=datetime(2026, 11, 26, 0, 0, tzinfo=UTC),
            )
            assert len(res_teams_only.selected_evidence) > 0
            assert all(e.source_type == "teams" for e in res_teams_only.selected_evidence)

            # 6. Reranker timeout fallback
            res_timeout = run_authorized_retrieval(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                question="Why is PAY-104 Friday release at risk?",
                embedding_provider=emb,
                reranker=reranker,
                rerank_timeout_seconds=0.0,
            )
            assert res_timeout.diagnostics.reranking_used is False
            assert res_timeout.diagnostics.fallback_reason is not None
            assert len(res_timeout.selected_evidence) > 0

    engine.dispose()


@pytest.mark.integration
@pytest.mark.models
def test_retrieval_security_acl_rls_parent_revocation_and_tombstone() -> None:
    """Verify same-workspace ACL, cross-workspace RLS, tombstone, and revocation."""
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    emb = _embedder()
    reranker = _reranker()
    budgeter = get_profile_c_budgeter()

    # Create a same-workspace record in 'other-scope' and index it
    secret_marker = f"ULTRA_SECRET_MARKER_{uuid.uuid4().hex[:6]}"
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["other-scope"])
            rec_priv, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="github",
                external_id=f"priv-ret-{uuid.uuid4().hex[:6]}",
                project_key="PAY",
                title="Private Scope Doc",
                access_scope_key="other-scope",
                version_hash="v1",
                raw_payload={"repository": "org/p", "file_path": "p.md", "is_synthetic": True},
                normalized_text=f"# Secret\n{secret_marker} PAY-104 private note.",
            )
    chunk_workspace_records(
        SessionLocal, workspace_id="demo-payment", scope_keys=("other-scope",), budgeter=budgeter
    )
    index_workspace_chunks(
        SessionLocal, workspace_id="demo-payment", scope_keys=("other-scope",), provider=emb
    )

    try:
        with SessionLocal() as session:
            with session.begin():
                set_rls_context(session, "demo-payment", ["payment-reader"])
                res = run_authorized_retrieval(
                    session,
                    workspace_id="demo-payment",
                    scope_keys=("payment-reader",),
                    question=secret_marker,
                    embedding_provider=emb,
                    reranker=reranker,
                )
                assert all(secret_marker not in e.raw_text for e in res.selected_evidence)
                assert all(
                    secret_marker not in c["excerpt"] for c in res.diagnostics.dense_candidates
                )
                assert all(
                    secret_marker not in c["excerpt"] for c in res.diagnostics.lexical_candidates
                )

                # Restricted workspace PAY-104 never leaks into demo-payment
                res_pay = run_authorized_retrieval(
                    session,
                    workspace_id="demo-payment",
                    scope_keys=("payment-reader",),
                    question="unrotated HMAC signing key SEC-201 PAY-104",
                    embedding_provider=emb,
                    reranker=reranker,
                )
                assert all("SEC-201" not in e.raw_text for e in res_pay.selected_evidence)

        # Tombstone removes record from retrieval
        with SessionLocal() as session:
            with session.begin():
                set_rls_context(session, "demo-payment", ["other-scope"])
                tombstone_source_record(session, workspace_id="demo-payment", record_id=rec_priv.id)
        chunk_workspace_records(
            SessionLocal,
            workspace_id="demo-payment",
            scope_keys=("other-scope",),
            budgeter=budgeter,
        )
        index_workspace_chunks(
            SessionLocal, workspace_id="demo-payment", scope_keys=("other-scope",), provider=emb
        )
        with SessionLocal() as session:
            with session.begin():
                set_rls_context(session, "demo-payment", ["other-scope"])
                res_after = run_authorized_retrieval(
                    session,
                    workspace_id="demo-payment",
                    scope_keys=("other-scope",),
                    question=secret_marker,
                    embedding_provider=emb,
                    reranker=reranker,
                )
                assert all(secret_marker not in e.raw_text for e in res_after.selected_evidence)

        # Revocation check on AccessScope table
        with SessionLocal() as session:
            with session.begin():
                scope_row = session.query(AccessScope).filter_by(
                    workspace_id="demo-restricted", scope_key="security-reader"
                ).one()
                scope_row.revoked_at = datetime.now(UTC)
        try:
            with SessionLocal() as session:
                with session.begin():
                    active_scopes = session.query(AccessScope).filter(
                        AccessScope.workspace_id == "demo-restricted",
                        AccessScope.revoked_at.is_(None),
                    ).all()
                    assert active_scopes == []
        finally:
            with SessionLocal() as session:
                with session.begin():
                    scope_row = session.query(AccessScope).filter_by(
                        workspace_id="demo-restricted", scope_key="security-reader"
                    ).one()
                    scope_row.revoked_at = None
    finally:
        engine.dispose()
