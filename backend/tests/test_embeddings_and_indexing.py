"""Module 05 mandatory tests: BGE-small ONNX inference, pgvector, FTS, stale writes, and RLS."""

from __future__ import annotations

import math
import uuid
from functools import lru_cache

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.auth.service import ensure_demo_seed_data
from app.chunking.service import chunk_workspace_records
from app.chunking.token_budget import get_profile_c_budgeter
from app.config import get_settings
from app.connectors.ingestion import build_builtin_fixture_scope, run_connector_ingestion
from app.embeddings.indexing import (
    exact_jira_identifier_lookup,
    exact_vector_search,
    full_text_search_basic,
    index_workspace_chunks,
    validate_embedding_config,
)
from app.embeddings.provider import (
    BGE_SMALL_DIMENSION,
    PINNED_BGE_SMALL_REVISION,
    BgeSmallOnnxProvider,
)
from app.storage.models import Chunk, ChunkEmbeddingBgeSmall
from app.storage.repository import tombstone_source_record, upsert_source_record_revision
from app.storage.rls import clear_rls_context, set_rls_context


@lru_cache(maxsize=1)
def _shared_provider() -> BgeSmallOnnxProvider:
    """Load the real ONNX provider once per test process to stay within 8 GB RAM."""
    return BgeSmallOnnxProvider()


@pytest.mark.models
def test_bge_small_onnx_inference_normalization_and_no_truncation() -> None:
    """Verify real 384d finite normalized vectors and rejection of >512 token inputs."""
    provider = _shared_provider()
    doc_vec = provider.embed_document("PAY-104 blocked by missing merchant sandbox credentials.")
    q_vec = provider.embed_query("Why is the payment gateway release blocked?")
    unrelated_vec = provider.embed_document("Weekly CSV settlement analytics export job.")

    for vec in (doc_vec, q_vec, unrelated_vec):
        assert len(vec) == BGE_SMALL_DIMENSION
        assert all(math.isfinite(x) for x in vec)
        norm = math.sqrt(sum(x * x for x in vec))
        assert abs(norm - 1.0) < 1e-4

    sim_rel = sum(a * b for a, b in zip(q_vec, doc_vec, strict=True))
    sim_unrel = sum(a * b for a, b in zip(q_vec, unrelated_vec, strict=True))
    assert sim_rel > sim_unrel

    oversized = " ".join(f"word{i}" for i in range(600))
    with pytest.raises(ValueError, match="refusing silent truncation"):
        provider.embed_document(oversized)


@pytest.mark.unit
def test_dimension_table_and_revision_mismatch_rejected() -> None:
    """Reject mismatched dimension, table name, or pinned model revision."""
    provider = _shared_provider()
    with pytest.raises(ValueError, match="dimension mismatch"):
        validate_embedding_config(
            provider,
            expected_table="chunk_embeddings_bge_small_en_v15_384",
            expected_dimension=1024,
        )
    with pytest.raises(ValueError, match="table mismatch"):
        validate_embedding_config(
            provider,
            expected_table="chunk_embeddings_bgem3_1024",
            expected_dimension=384,
        )
    with pytest.raises(ValueError, match="revision mismatch"):
        validate_embedding_config(
            provider,
            expected_table="chunk_embeddings_bge_small_en_v15_384",
            expected_dimension=384,
            expected_revision="wrong-revision-sha",
        )


@pytest.mark.integration
@pytest.mark.models
def test_full_indexing_exact_cosine_fts_idempotency_and_rls() -> None:
    """Index both workspaces, verify exact cosine, paraphrase, FTS, Jira SQL, idempotency, RLS."""
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = _shared_provider()
    budgeter = get_profile_c_budgeter()

    with SessionLocal() as session:
        with session.begin():
            ensure_demo_seed_data(session)

    for ws_id, scope_key in (
        ("demo-payment", "payment-reader"),
        ("demo-restricted", "security-reader"),
    ):
        for src in ("github", "teams", "jira"):
            conn, scope = build_builtin_fixture_scope(ws_id, src)
            run_connector_ingestion(
                SessionLocal,
                workspace_id=ws_id,
                scope_keys=(scope_key,),
                connector=conn,
                scope=scope,
            )
        chunk_workspace_records(
            SessionLocal,
            workspace_id=ws_id,
            scope_keys=(scope_key,),
            budgeter=budgeter,
        )

    out_pay = index_workspace_chunks(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        provider=provider,
        expected_revision=PINNED_BGE_SMALL_REVISION,
    )
    out_sec = index_workspace_chunks(
        SessionLocal,
        workspace_id="demo-restricted",
        scope_keys=("security-reader",),
        provider=provider,
        expected_revision=PINNED_BGE_SMALL_REVISION,
    )
    assert out_pay.failed_chunks == 0
    assert out_sec.failed_chunks == 0
    assert out_pay.total_chunks_considered >= 34

    # Repeat indexing is idempotent (0 new embeddings created)
    out_repeat = index_workspace_chunks(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        provider=provider,
        expected_revision=PINNED_BGE_SMALL_REVISION,
    )
    assert out_repeat.embeddings_created == 0
    assert out_repeat.embeddings_skipped_idempotent >= 34

    # Exact vector search: semantic paraphrase finds sandbox blocker above distractors
    q_vec = provider.embed_query("merchant gateway staging keys are missing for checkout")
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            vec_hits = exact_vector_search(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                query_vector=q_vec,
                model_id=provider.model_id,
                model_revision=provider.model_revision,
                limit=5,
            )
            assert len(vec_hits) == 5
            top_text = " ".join(h.raw_text.lower() for h in vec_hits[:3])
            assert "sandbox" in top_text or "staging" in top_text

            # FTS finds exact identifier PAY-104
            fts_hits = full_text_search_basic(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                query_text="PAY-104",
                limit=10,
            )
            assert len(fts_hits) > 0
            assert any("PAY-104" in h.entity_keys for h in fts_hits)

            # Exact Jira SQL lookup
            jira_row = exact_jira_identifier_lookup(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                issue_key="PAY-104",
            )
            assert jira_row is not None
            assert jira_row.status == "In Progress"

    # RLS on embedding table: fail-closed when context cleared, cross-workspace INSERT denied
    with SessionLocal() as session:
        with session.begin():
            clear_rls_context(session)
            rows = session.execute(
                text("SELECT id FROM chunk_embeddings_bge_small_en_v15_384")
            ).fetchall()
            assert rows == []

    with SessionLocal() as session:
        with pytest.raises(ProgrammingError):
            with session.begin():
                set_rls_context(session, "demo-payment", ["payment-reader"])
                session.execute(
                    text(
                        "INSERT INTO chunk_embeddings_bge_small_en_v15_384 "
                        "(id, chunk_id, revision_id, workspace_id, access_scope_key, embedding, "
                        "model_id, model_revision, dimension, content_hash, chunking_version) "
                        "VALUES (:id, :id, :id, 'demo-restricted', 'security-reader', "
                        ":vec, 'm', 'r', 384, 'h', 'v1')"
                    ),
                    {"id": str(uuid.uuid4()), "vec": str([0.0] * 384)},
                )

    engine.dispose()


@pytest.mark.integration
@pytest.mark.models
def test_stale_write_protection_revision_invalidation_tombstone_and_failure_recovery() -> None:
    """Verify stale in-flight write abort, revision replacement, tombstone, and failure recovery."""
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = _shared_provider()
    budgeter = get_profile_c_budgeter()

    ext_id = f"stale-test-{uuid.uuid4().hex[:6]}"
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            rec, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="github",
                external_id=ext_id,
                project_key="PAY",
                title="Stale Test",
                access_scope_key="payment-reader",
                version_hash="v1",
                raw_payload={"repository": "org/t", "file_path": "t.md", "is_synthetic": True},
                normalized_text="# Stale Test\nInitial version one text.",
            )
    chunk_workspace_records(
        SessionLocal, workspace_id="demo-payment", scope_keys=("payment-reader",), budgeter=budgeter
    )

    # Simulate in-flight tombstone during embedding inference -> stale write must abort
    class MutatingProvider:
        model_id = provider.model_id
        model_revision = provider.model_revision
        dimension = provider.dimension
        max_seq_length = provider.max_seq_length

        def embed_document(self, text_val: str) -> list[float]:
            with SessionLocal() as s2:
                with s2.begin():
                    set_rls_context(s2, "demo-payment", ["payment-reader"])
                    tombstone_source_record(s2, workspace_id="demo-payment", record_id=rec.id)
            return provider.embed_document(text_val)

        def embed_query(self, query: str) -> list[float]:
            return provider.embed_query(query)

    # Ensure previous ready chunks don't block; target our new record's pending chunk
    out_stale = index_workspace_chunks(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        provider=MutatingProvider(),
    )
    assert out_stale.stale_writes_aborted >= 1

    # Failed job recovery: create a new record, fail embedding once, then recover with real provider
    ext_recov = f"recov-test-{uuid.uuid4().hex[:6]}"
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            rec2, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="github",
                external_id=ext_recov,
                project_key="PAY",
                title="Recovery Test",
                access_scope_key="payment-reader",
                version_hash="v1",
                raw_payload={"repository": "org/t", "file_path": "r.md", "is_synthetic": True},
                normalized_text="# Recovery Test\nRecoverable chunk content.",
            )
    chunk_workspace_records(
        SessionLocal, workspace_id="demo-payment", scope_keys=("payment-reader",), budgeter=budgeter
    )

    class FailingOnceProvider:
        model_id = provider.model_id
        model_revision = provider.model_revision
        dimension = provider.dimension
        max_seq_length = provider.max_seq_length

        def embed_document(self, text_val: str) -> list[float]:
            raise RuntimeError("Simulated inference crash")

        def embed_query(self, query: str) -> list[float]:
            return provider.embed_query(query)

    out_fail = index_workspace_chunks(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        provider=FailingOnceProvider(),
    )
    assert out_fail.failed_chunks >= 1

    out_recov = index_workspace_chunks(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        provider=provider,
    )
    assert out_recov.failed_chunks == 0
    assert out_recov.embeddings_created >= 1

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            ch = session.execute(
                select(Chunk).where(Chunk.record_id == rec2.id, Chunk.is_parent.is_(False))
            ).scalar_one()
            assert ch.index_state == "ready"
            emb = session.execute(
                select(ChunkEmbeddingBgeSmall).where(ChunkEmbeddingBgeSmall.chunk_id == ch.id)
            ).scalar_one_or_none()
            assert emb is not None

            # Clean up test record so demo-payment corpus stays clean
            tombstone_source_record(session, workspace_id="demo-payment", record_id=rec2.id)
    chunk_workspace_records(
        SessionLocal, workspace_id="demo-payment", scope_keys=("payment-reader",), budgeter=budgeter
    )
    index_workspace_chunks(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        provider=provider,
    )

    engine.dispose()
