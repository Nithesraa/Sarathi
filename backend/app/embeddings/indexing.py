"""pgvector + PostgreSQL FTS indexing service, stale-write revalidation, and search."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.embeddings.provider import EmbeddingProvider
from app.storage.models import (
    Chunk,
    ChunkEmbeddingBgeSmall,
    JiraIssueState,
    SourceRecord,
    SourceRevision,
)
from app.storage.rls import set_rls_context


@dataclass
class IndexingOutcome:
    """Measured metrics from indexing a workspace's chunks."""

    workspace_id: str
    total_chunks_considered: int = 0
    embeddings_created: int = 0
    embeddings_skipped_idempotent: int = 0
    stale_embeddings_deleted: int = 0
    stale_writes_aborted: int = 0
    failed_chunks: int = 0
    per_source_created: dict[str, int] = field(
        default_factory=lambda: {"github": 0, "teams": 0, "jira": 0}
    )
    elapsed_ms: float = 0.0
    avg_chunk_embed_ms: float = 0.0


@dataclass(frozen=True)
class VectorSearchHit:
    """Authorized exact cosine search result."""

    chunk_id: uuid.UUID
    record_id: uuid.UUID
    source_type: str
    chunk_type: str
    raw_text: str
    embedding_text: str
    cosine_distance: float
    cosine_similarity: float
    source_locator: dict
    entity_keys: list[str]


@dataclass(frozen=True)
class FtsSearchHit:
    """Authorized PostgreSQL full-text search result (ts_rank_cd, not BM25)."""

    chunk_id: uuid.UUID
    record_id: uuid.UUID
    source_type: str
    raw_text: str
    rank_score: float
    entity_keys: list[str]


def validate_embedding_config(
    provider: EmbeddingProvider,
    *,
    expected_table: str,
    expected_dimension: int,
    expected_revision: str | None = None,
) -> None:
    """Reject dimension, table, or model revision mismatches before indexing/querying."""
    if expected_dimension != provider.dimension:
        raise ValueError(
            f"Embedding dimension mismatch: config={expected_dimension} vs "
            f"provider={provider.dimension}"
        )
    if expected_table != ChunkEmbeddingBgeSmall.__tablename__:
        raise ValueError(
            f"Embedding table mismatch: config={expected_table} vs "
            f"schema={ChunkEmbeddingBgeSmall.__tablename__}"
        )
    if expected_revision is not None and expected_revision != provider.model_revision:
        raise ValueError(
            f"Model revision mismatch: expected={expected_revision} vs "
            f"provider={provider.model_revision}"
        )


def index_workspace_chunks(
    session_factory: sessionmaker[Session],
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    provider: EmbeddingProvider,
    expected_table: str = ChunkEmbeddingBgeSmall.__tablename__,
    expected_dimension: int = 384,
    expected_revision: str | None = None,
    batch_limit: int | None = None,
) -> IndexingOutcome:
    """Index pending/failed chunks into pgvector and PostgreSQL FTS without long DB locks."""
    validate_embedding_config(
        provider,
        expected_table=expected_table,
        expected_dimension=expected_dimension,
        expected_revision=expected_revision,
    )

    t0 = time.perf_counter()
    outcome = IndexingOutcome(workspace_id=workspace_id)

    # Phase 1: Short transaction — invalidate stale embeddings & fetch pending work
    work_items: list[tuple[uuid.UUID, uuid.UUID, str, str, str, str, str]] = []
    with session_factory() as session:
        with session.begin():
            set_rls_context(session, workspace_id, scope_keys)

            # Remove embeddings belonging to inactive/deleted chunks or mismatched content/revision
            inactive_chunk_ids = (
                session.execute(
                    select(Chunk.id).where(
                        Chunk.workspace_id == workspace_id,
                        Chunk.is_active.is_(False),
                    )
                )
                .scalars()
                .all()
            )
            if inactive_chunk_ids:
                del_res = session.execute(
                    delete(ChunkEmbeddingBgeSmall).where(
                        ChunkEmbeddingBgeSmall.chunk_id.in_(inactive_chunk_ids)
                    )
                )
                outcome.stale_embeddings_deleted += int(del_res.rowcount or 0)

            stale_model_del = session.execute(
                delete(ChunkEmbeddingBgeSmall).where(
                    ChunkEmbeddingBgeSmall.workspace_id == workspace_id,
                    or_(
                        ChunkEmbeddingBgeSmall.model_id != provider.model_id,
                        ChunkEmbeddingBgeSmall.model_revision != provider.model_revision,
                    ),
                )
            )
            outcome.stale_embeddings_deleted += int(stale_model_del.rowcount or 0)

            active_chunks = session.execute(
                select(Chunk)
                .join(SourceRecord, SourceRecord.id == Chunk.record_id)
                .join(SourceRevision, SourceRevision.id == Chunk.revision_id)
                .where(
                    Chunk.workspace_id == workspace_id,
                    Chunk.access_scope_key.in_(scope_keys),
                    Chunk.is_parent.is_(False),
                    Chunk.is_active.is_(True),
                    SourceRecord.is_deleted.is_(False),
                    SourceRevision.is_active.is_(True),
                    SourceRevision.is_tombstone.is_(False),
                )
                .order_by(Chunk.source_type, Chunk.record_id, Chunk.chunk_index)
            ).scalars().all()

            for ch in active_chunks:
                outcome.total_chunks_considered += 1
                existing_emb = session.execute(
                    select(ChunkEmbeddingBgeSmall).where(
                        ChunkEmbeddingBgeSmall.chunk_id == ch.id,
                        ChunkEmbeddingBgeSmall.model_id == provider.model_id,
                        ChunkEmbeddingBgeSmall.model_revision == provider.model_revision,
                    )
                ).scalar_one_or_none()

                if (
                    existing_emb is not None
                    and existing_emb.content_hash == ch.content_hash
                    and ch.index_state == "ready"
                    and ch.search_vector is not None
                    and ch.search_vector_simple is not None
                ):
                    outcome.embeddings_skipped_idempotent += 1
                    continue

                if existing_emb is not None and existing_emb.content_hash != ch.content_hash:
                    session.delete(existing_emb)
                    outcome.stale_embeddings_deleted += 1

                work_items.append(
                    (
                        ch.id,
                        ch.revision_id,
                        ch.source_type,
                        ch.access_scope_key,
                        ch.embedding_text,
                        ch.content_hash,
                        ch.chunking_version,
                    )
                )
                if batch_limit is not None and len(work_items) >= batch_limit:
                    break

    # Phase 2 & 3: Embed batch_size=1 outside DB lock, then revalidate & commit per chunk
    embed_times_ms: list[float] = []
    for (
        chunk_id,
        revision_id,
        source_type,
        access_scope_key,
        emb_text,
        content_hash,
        chunking_ver,
    ) in work_items:
        t_chunk = time.perf_counter()
        try:
            vector = provider.embed_document(emb_text)
        except Exception:
            outcome.failed_chunks += 1
            with session_factory() as session:
                with session.begin():
                    set_rls_context(session, workspace_id, scope_keys)
                    session.execute(
                        update(Chunk).where(Chunk.id == chunk_id).values(index_state="failed")
                    )
            continue
        embed_times_ms.append((time.perf_counter() - t_chunk) * 1000)

        # Short write transaction with strict stale-write revalidation
        with session_factory() as session:
            with session.begin():
                set_rls_context(session, workspace_id, scope_keys)
                live_row = session.execute(
                    select(Chunk, SourceRecord, SourceRevision)
                    .join(SourceRecord, SourceRecord.id == Chunk.record_id)
                    .join(SourceRevision, SourceRevision.id == Chunk.revision_id)
                    .where(
                        Chunk.id == chunk_id,
                        Chunk.access_scope_key.in_(scope_keys),
                        Chunk.is_active.is_(True),
                        SourceRecord.is_deleted.is_(False),
                        SourceRevision.id == revision_id,
                        SourceRevision.is_active.is_(True),
                        SourceRevision.is_tombstone.is_(False),
                    )
                ).first()

                if live_row is None or live_row[0].content_hash != content_hash:
                    outcome.stale_writes_aborted += 1
                    continue

                session.execute(
                    delete(ChunkEmbeddingBgeSmall).where(
                        ChunkEmbeddingBgeSmall.chunk_id == chunk_id,
                        ChunkEmbeddingBgeSmall.model_id == provider.model_id,
                        ChunkEmbeddingBgeSmall.model_revision == provider.model_revision,
                    )
                )
                session.add(
                    ChunkEmbeddingBgeSmall(
                        id=uuid.uuid4(),
                        chunk_id=chunk_id,
                        revision_id=revision_id,
                        workspace_id=workspace_id,
                        access_scope_key=access_scope_key,
                        embedding=vector,
                        model_id=provider.model_id,
                        model_revision=provider.model_revision,
                        dimension=provider.dimension,
                        content_hash=content_hash,
                        chunking_version=chunking_ver,
                    )
                )
                session.execute(
                    update(Chunk)
                    .where(Chunk.id == chunk_id)
                    .values(
                        index_state="ready",
                        search_vector=func.to_tsvector("english", emb_text),
                        search_vector_simple=func.to_tsvector("simple", emb_text),
                    )
                )
                outcome.embeddings_created += 1
                outcome.per_source_created[source_type] = (
                    outcome.per_source_created.get(source_type, 0) + 1
                )

    outcome.elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    outcome.avg_chunk_embed_ms = (
        round(sum(embed_times_ms) / len(embed_times_ms), 2) if embed_times_ms else 0.0
    )
    return outcome


def exact_vector_search(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    query_vector: list[float],
    model_id: str,
    model_revision: str,
    limit: int = 20,
) -> list[VectorSearchHit]:
    """Authorized exact cosine distance search over ready active chunks."""
    if len(query_vector) != 384:
        raise ValueError(f"Query vector dimension {len(query_vector)} != 384")

    dist_expr = ChunkEmbeddingBgeSmall.embedding.cosine_distance(query_vector)
    stmt = (
        select(Chunk, dist_expr.label("cosine_dist"))
        .join(ChunkEmbeddingBgeSmall, ChunkEmbeddingBgeSmall.chunk_id == Chunk.id)
        .join(SourceRecord, SourceRecord.id == Chunk.record_id)
        .join(SourceRevision, SourceRevision.id == Chunk.revision_id)
        .where(
            Chunk.workspace_id == workspace_id,
            Chunk.access_scope_key.in_(scope_keys),
            Chunk.is_parent.is_(False),
            Chunk.is_active.is_(True),
            Chunk.index_state == "ready",
            SourceRecord.is_deleted.is_(False),
            SourceRevision.is_active.is_(True),
            SourceRevision.is_tombstone.is_(False),
            ChunkEmbeddingBgeSmall.model_id == model_id,
            ChunkEmbeddingBgeSmall.model_revision == model_revision,
        )
        .order_by(dist_expr.asc())
        .limit(limit)
    )
    rows = session.execute(stmt).all()
    return [
        VectorSearchHit(
            chunk_id=ch.id,
            record_id=ch.record_id,
            source_type=ch.source_type,
            chunk_type=ch.chunk_type,
            raw_text=ch.raw_text,
            embedding_text=ch.embedding_text,
            cosine_distance=float(dist),
            cosine_similarity=round(1.0 - float(dist), 6),
            source_locator=ch.source_locator,
            entity_keys=list(ch.entity_keys),
        )
        for ch, dist in rows
    ]


def full_text_search_basic(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    query_text: str,
    limit: int = 20,
) -> list[FtsSearchHit]:
    """Basic PostgreSQL FTS verification (ts_rank_cd on english + simple tsvectors, not BM25)."""
    tsq_en = func.plainto_tsquery("english", query_text)
    tsq_simple = func.plainto_tsquery("simple", query_text)
    rank_expr = func.ts_rank_cd(Chunk.search_vector, tsq_en) + func.ts_rank_cd(
        Chunk.search_vector_simple, tsq_simple
    )

    stmt = (
        select(Chunk, rank_expr.label("rank_score"))
        .join(SourceRecord, SourceRecord.id == Chunk.record_id)
        .join(SourceRevision, SourceRevision.id == Chunk.revision_id)
        .where(
            Chunk.workspace_id == workspace_id,
            Chunk.access_scope_key.in_(scope_keys),
            Chunk.is_parent.is_(False),
            Chunk.is_active.is_(True),
            Chunk.index_state == "ready",
            SourceRecord.is_deleted.is_(False),
            SourceRevision.is_active.is_(True),
            SourceRevision.is_tombstone.is_(False),
            or_(
                Chunk.search_vector.op("@@")(tsq_en),
                Chunk.search_vector_simple.op("@@")(tsq_simple),
            ),
        )
        .order_by(rank_expr.desc())
        .limit(limit)
    )
    rows = session.execute(stmt).all()
    return [
        FtsSearchHit(
            chunk_id=ch.id,
            record_id=ch.record_id,
            source_type=ch.source_type,
            raw_text=ch.raw_text,
            rank_score=float(score),
            entity_keys=list(ch.entity_keys),
        )
        for ch, score in rows
    ]


def exact_jira_identifier_lookup(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    issue_key: str,
) -> JiraIssueState | None:
    """Authorized exact SQL B-tree lookup on jira_issues."""
    stmt = (
        select(JiraIssueState)
        .join(SourceRecord, SourceRecord.id == JiraIssueState.record_id)
        .where(
            JiraIssueState.workspace_id == workspace_id,
            JiraIssueState.issue_key == issue_key,
            SourceRecord.access_scope_key.in_(scope_keys),
            SourceRecord.is_deleted.is_(False),
        )
    )
    return session.execute(stmt).scalar_one_or_none()
