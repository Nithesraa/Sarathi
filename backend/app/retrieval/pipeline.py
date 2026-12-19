"""Authorized hybrid retrieval, RRF, reranking, parent expansion, and diagnostics."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.chunking.service import get_authorized_parent_chunk
from app.connectors.jira_mapping import expand_jira_key_aliases
from app.embeddings.provider import EmbeddingProvider
from app.retrieval.lexical import lexical_search
from app.retrieval.reranker import RerankerProvider, RerankerTimeoutError
from app.retrieval.router import QueryRoute, route_query
from app.retrieval.rrf import RankedCandidate, reciprocal_rank_fusion
from app.storage.models import (
    Chunk,
    ChunkEmbeddingBgeSmall,
    DeliveryEvent,
    Entity,
    EntityLink,
    GitHubDeployment,
    JiraIssueState,
    SourceRecord,
    SourceRevision,
)


@dataclass(frozen=True)
class RerankedEvidence:
    """Final selected child evidence with rank history and authorized parent context."""

    chunk_id: uuid.UUID
    record_id: uuid.UUID
    parent_chunk_id: uuid.UUID | None
    source_type: str
    chunk_type: str
    raw_text: str
    embedding_text: str
    source_locator: dict[str, Any]
    entity_keys: tuple[str, ...]
    dense_rank: int | None
    dense_score: float | None
    lexical_rank: int | None
    lexical_score: float | None
    rrf_rank: int
    rrf_score: float
    rerank_score: float | None
    final_rank: int
    parent_text: str | None = None


@dataclass(frozen=True)
class ExactJiraLookupResult:
    """Structured exact SQL answer without embedding or reranking."""

    issue_key: str
    project_key: str
    summary: str
    status: str
    priority: str | None
    assignee: str | None
    due_date: datetime | None
    recent_events: tuple[dict[str, Any], ...]


@dataclass
class RetrievalDiagnostics:
    """Authorized Retrieval Inspector payload (never exposes unauthorized candidates)."""

    route: QueryRoute
    bypassed_retrieval: bool
    reranking_used: bool
    fallback_reason: str | None
    dense_candidates: list[dict[str, Any]] = field(default_factory=list)
    lexical_candidates: list[dict[str, Any]] = field(default_factory=list)
    rrf_candidates: list[dict[str, Any]] = field(default_factory=list)
    reranked_candidates: list[dict[str, Any]] = field(default_factory=list)
    timings_ms: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class ExactDeploymentLookupResult:
    """Structured exact SQL deployment status without calling Gemini."""

    repository: str
    environment: str
    sha: str
    current_status: str
    updated_at: datetime
    record_id: uuid.UUID
    source_url: str | None
    description: str | None


@dataclass(frozen=True)
class RetrievalResult:
    """Complete output of authorized retrieval pipeline."""

    route: QueryRoute
    exact_lookups: tuple[ExactJiraLookupResult, ...]
    selected_evidence: tuple[RerankedEvidence, ...]
    diagnostics: RetrievalDiagnostics
    deployment_lookups: tuple[ExactDeploymentLookupResult, ...] = ()


def _authorized_dense_search(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    query_vector: list[float],
    model_id: str,
    model_revision: str,
    source_types: tuple[str, ...] | None,
    date_from: datetime | None,
    date_to: datetime | None,
    limit: int,
) -> list[dict[str, Any]]:
    dist_expr = ChunkEmbeddingBgeSmall.embedding.cosine_distance(query_vector)
    filters = [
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
    ]
    if source_types:
        filters.append(Chunk.source_type.in_(source_types))
    if date_from is not None:
        filters.append(Chunk.event_time >= date_from)
    if date_to is not None:
        filters.append(Chunk.event_time <= date_to)

    stmt = (
        select(Chunk, dist_expr.label("cosine_dist"))
        .join(ChunkEmbeddingBgeSmall, ChunkEmbeddingBgeSmall.chunk_id == Chunk.id)
        .join(SourceRecord, SourceRecord.id == Chunk.record_id)
        .join(SourceRevision, SourceRevision.id == Chunk.revision_id)
        .where(*filters)
        .order_by(dist_expr.asc(), Chunk.id.asc())
        .limit(limit)
    )
    rows = session.execute(stmt).all()
    return [
        {
            "chunk_id": ch.id,
            "record_id": ch.record_id,
            "parent_chunk_id": ch.parent_chunk_id,
            "source_type": ch.source_type,
            "chunk_type": ch.chunk_type,
            "raw_text": ch.raw_text,
            "embedding_text": ch.embedding_text,
            "source_locator": ch.source_locator,
            "entity_keys": tuple(ch.entity_keys),
            "score": round(1.0 - float(dist), 6),
            "rank": idx,
        }
        for idx, (ch, dist) in enumerate(rows, start=1)
    ]


def _run_exact_jira_sql(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    issue_keys: tuple[str, ...],
    is_count_query: bool,
) -> tuple[ExactJiraLookupResult, ...]:
    filters = [
        JiraIssueState.workspace_id == workspace_id,
        SourceRecord.access_scope_key.in_(scope_keys),
        SourceRecord.is_deleted.is_(False),
    ]
    if issue_keys and not is_count_query:
        expanded_keys = expand_jira_key_aliases(workspace_id, issue_keys)
        filters.append(JiraIssueState.issue_key.in_(expanded_keys))

    issues = (
        session.execute(
            select(JiraIssueState)
            .join(SourceRecord, SourceRecord.id == JiraIssueState.record_id)
            .where(*filters)
            .order_by(JiraIssueState.issue_key.asc())
        )
        .scalars()
        .all()
    )

    results: list[ExactJiraLookupResult] = []
    for iss in issues:
        evs = (
            session.execute(
                select(DeliveryEvent)
                .where(
                    DeliveryEvent.workspace_id == workspace_id,
                    DeliveryEvent.record_id == iss.record_id,
                )
                .order_by(DeliveryEvent.event_time.asc())
            )
            .scalars()
            .all()
        )
        results.append(
            ExactJiraLookupResult(
                issue_key=iss.issue_key,
                project_key=iss.project_key,
                summary=iss.summary,
                status=iss.status,
                priority=iss.priority,
                assignee=iss.assignee,
                due_date=iss.due_date,
                recent_events=tuple(
                    {
                        "event_type": e.event_type,
                        "actor": e.actor,
                        "summary": e.summary,
                        "event_time": e.event_time.isoformat(),
                    }
                    for e in evs
                ),
            )
        )
    return tuple(results)


def run_authorized_retrieval(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    question: str,
    embedding_provider: EmbeddingProvider,
    reranker: RerankerProvider | None = None,
    source_types: tuple[str, ...] | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    dense_top_k: int = 20,
    lexical_top_k: int = 20,
    rerank_top_n: int = 10,
    evidence_top_k: int = 5,
    rerank_timeout_seconds: float = 30.0,
    expand_parents: bool = True,
) -> RetrievalResult:
    """Execute deterministic routing -> hybrid search -> RRF -> rerank -> parent expansion."""
    t_total = time.perf_counter()
    routed = route_query(question)
    timings: dict[str, float] = {}

    if routed.bypass_retrieval:
        t_sql = time.perf_counter()
        if routed.route == "exact_deployment_lookup":
            deps = (
                session.execute(
                    select(GitHubDeployment)
                    .join(SourceRecord, SourceRecord.id == GitHubDeployment.record_id)
                    .where(
                        GitHubDeployment.workspace_id == workspace_id,
                        GitHubDeployment.access_scope_key.in_(scope_keys),
                        SourceRecord.access_scope_key.in_(scope_keys),
                        SourceRecord.is_deleted.is_(False),
                    )
                    .order_by(
                        GitHubDeployment.environment.asc(),
                        GitHubDeployment.updated_at.desc(),
                    )
                )
                .scalars()
                .all()
            )
            dep_results = tuple(
                ExactDeploymentLookupResult(
                    repository=d.repository,
                    environment=d.environment,
                    sha=d.sha,
                    current_status=d.current_status or "Unverified",
                    updated_at=d.updated_at,
                    record_id=d.record_id,
                    source_url=d.source_url,
                    description=(
                        d.status_history[-1].get("description")
                        if d.status_history
                        else None
                    ),
                )
                for d in deps
            )
            timings["exact_sql_ms"] = round((time.perf_counter() - t_sql) * 1000, 2)
            timings["total_ms"] = round((time.perf_counter() - t_total) * 1000, 2)
            return RetrievalResult(
                route=routed.route,
                exact_lookups=(),
                selected_evidence=(),
                deployment_lookups=dep_results,
                diagnostics=RetrievalDiagnostics(
                    route=routed.route,
                    bypassed_retrieval=True,
                    reranking_used=False,
                    fallback_reason="Bypassed retrieval for exact structured deployment lookup",
                    timings_ms=timings,
                ),
            )
        exact = _run_exact_jira_sql(
            session,
            workspace_id=workspace_id,
            scope_keys=scope_keys,
            issue_keys=routed.issue_keys,
            is_count_query=routed.is_count_query,
        )
        timings["exact_sql_ms"] = round((time.perf_counter() - t_sql) * 1000, 2)
        timings["total_ms"] = round((time.perf_counter() - t_total) * 1000, 2)
        return RetrievalResult(
            route=routed.route,
            exact_lookups=exact,
            selected_evidence=(),
            diagnostics=RetrievalDiagnostics(
                route=routed.route,
                bypassed_retrieval=True,
                reranking_used=False,
                fallback_reason="Bypassed retrieval for exact structured Jira lookup",
                timings_ms=timings,
            ),
        )

    # 1. Dense branch (Top-20)
    t_dense = time.perf_counter()
    q_vec = embedding_provider.embed_query(question)
    dense_items = _authorized_dense_search(
        session,
        workspace_id=workspace_id,
        scope_keys=scope_keys,
        query_vector=q_vec,
        model_id=embedding_provider.model_id,
        model_revision=embedding_provider.model_revision,
        source_types=source_types,
        date_from=date_from,
        date_to=date_to,
        limit=dense_top_k,
    )
    timings["dense_ms"] = round((time.perf_counter() - t_dense) * 1000, 2)

    # 2. Lexical branch (Top-20, PostgreSQL FTS ts_rank_cd)
    t_lex = time.perf_counter()
    lex_hits, _ = lexical_search(
        session,
        workspace_id=workspace_id,
        scope_keys=scope_keys,
        question=question,
        source_types=source_types,
        date_from=date_from,
        date_to=date_to,
        limit=lexical_top_k,
    )
    lexical_items = [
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
        for h in lex_hits
    ]
    timings["lexical_ms"] = round((time.perf_counter() - t_lex) * 1000, 2)

    # 3. Reciprocal Rank Fusion
    t_rrf = time.perf_counter()
    fused: list[RankedCandidate] = reciprocal_rank_fusion(dense_items, lexical_items)
    timings["rrf_ms"] = round((time.perf_counter() - t_rrf) * 1000, 2)

    # 4. Cross-Encoder Reranking (Top-10 candidates, explicit fallback on timeout/error)
    rerank_pool = fused[:rerank_top_n]
    reranking_used = False
    fallback_reason: str | None = None
    reranked_rows: list[tuple[RankedCandidate, float | None]] = []

    if reranker is not None and rerank_pool:
        t_rerank = time.perf_counter()
        try:
            scores = reranker.rerank(
                question,
                [c.embedding_text for c in rerank_pool],
                timeout_seconds=rerank_timeout_seconds,
            )
            paired = list(zip(rerank_pool, scores, strict=True))
            paired.sort(key=lambda pair: (-pair[1], pair[0].rrf_rank))
            reranked_rows = paired
            reranking_used = True
        except RerankerTimeoutError as exc:
            fallback_reason = str(exc)
            reranked_rows = [(c, None) for c in rerank_pool]
        except Exception as exc:
            fallback_reason = f"Reranker failed ({type(exc).__name__}); using RRF fallback"
            reranked_rows = [(c, None) for c in rerank_pool]
        timings["rerank_ms"] = round((time.perf_counter() - t_rerank) * 1000, 2)
    else:
        fallback_reason = "Reranker disabled or no candidates"
        reranked_rows = [(c, None) for c in rerank_pool]

    # 5. Select Top-K (3-5) + preserve mandatory exact-identifier evidence from fused pool
    selected_rows = list(reranked_rows[:evidence_top_k])
    selected_ids = {c.chunk_id for c, _ in selected_rows}
    if routed.issue_keys:
        for cand in fused:
            if cand.chunk_id not in selected_ids and any(
                k in cand.entity_keys for k in routed.issue_keys
            ):
                selected_rows.append((cand, None))
                selected_ids.add(cand.chunk_id)
                if len(selected_rows) >= evidence_top_k + 2:
                    break

    # 6. Authorized Parent Expansion & Overlap Deduplication
    t_exp = time.perf_counter()
    selected_evidence: list[RerankedEvidence] = []
    seen_texts: set[str] = set()
    for final_idx, (cand, r_score) in enumerate(selected_rows, start=1):
        norm_key = " ".join(cand.raw_text.split())
        if norm_key in seen_texts:
            continue
        seen_texts.add(norm_key)

        parent_text: str | None = None
        if expand_parents and cand.parent_chunk_id is not None:
            parent_chunk = get_authorized_parent_chunk(
                session,
                workspace_id=workspace_id,
                scope_keys=scope_keys,
                parent_id=cand.parent_chunk_id,
            )
            if parent_chunk is not None:
                parent_text = parent_chunk.raw_text

        selected_evidence.append(
            RerankedEvidence(
                chunk_id=cand.chunk_id,
                record_id=cand.record_id,
                parent_chunk_id=cand.parent_chunk_id,
                source_type=cand.source_type,
                chunk_type=cand.chunk_type,
                raw_text=cand.raw_text,
                embedding_text=cand.embedding_text,
                source_locator=cand.source_locator,
                entity_keys=cand.entity_keys,
                dense_rank=cand.dense_rank,
                dense_score=cand.dense_score,
                lexical_rank=cand.lexical_rank,
                lexical_score=cand.lexical_score,
                rrf_rank=cand.rrf_rank,
                rrf_score=round(cand.rrf_score, 8),
                rerank_score=round(r_score, 6) if r_score is not None else None,
                final_rank=final_idx,
                parent_text=parent_text,
            )
        )
    timings["expansion_ms"] = round((time.perf_counter() - t_exp) * 1000, 2)

    # 5. Bounded dependency-aware expansion via verified EntityLink records (max 2)
    q_low = question.lower()
    if any(
        kw in q_low
        for kw in ("block", "depend", "risk", "commit", "approval", "conflict", "gap")
    ):
        seed_keys = {k for ev in selected_evidence for k in ev.entity_keys}
        if seed_keys:
            seen_recs = {ev.record_id for ev in selected_evidence}
            linked_rec_ids = (
                session.execute(
                    select(EntityLink.evidence_record_id)
                    .join(
                        Entity,
                        or_(
                            Entity.id == EntityLink.source_entity_id,
                            Entity.id == EntityLink.target_entity_id,
                        ),
                    )
                    .where(
                        EntityLink.workspace_id == workspace_id,
                        EntityLink.verification_state == "verified",
                        EntityLink.access_scope_key.in_(scope_keys),
                        Entity.canonical_key.in_(seed_keys),
                        EntityLink.evidence_record_id.notin_(seen_recs),
                    )
                    .limit(4)
                )
                .scalars()
                .all()
            )
            if linked_rec_ids:
                stmt = (
                    select(Chunk)
                    .join(SourceRecord, SourceRecord.id == Chunk.record_id)
                    .where(
                        Chunk.workspace_id == workspace_id,
                        Chunk.record_id.in_(linked_rec_ids),
                        Chunk.is_parent.is_(False),
                        Chunk.is_active.is_(True),
                        Chunk.index_state == "ready",
                        Chunk.access_scope_key.in_(scope_keys),
                        SourceRecord.is_deleted.is_(False),
                    )
                    .limit(2)
                )
                if source_types:
                    stmt = stmt.where(Chunk.source_type.in_(source_types))
                for dep_chunk in session.execute(stmt).scalars().all():
                    norm_key = " ".join(dep_chunk.raw_text.split())
                    if norm_key in seen_texts or dep_chunk.record_id in seen_recs:
                        continue
                    seen_texts.add(norm_key)
                    seen_recs.add(dep_chunk.record_id)
                    selected_evidence.append(
                        RerankedEvidence(
                            chunk_id=dep_chunk.id,
                            record_id=dep_chunk.record_id,
                            parent_chunk_id=dep_chunk.parent_chunk_id,
                            source_type=dep_chunk.source_type,
                            chunk_type=dep_chunk.chunk_type,
                            raw_text=dep_chunk.raw_text,
                            embedding_text=dep_chunk.embedding_text,
                            source_locator=dep_chunk.source_locator or {},
                            entity_keys=tuple(dep_chunk.entity_keys or ()),
                            dense_rank=None,
                            dense_score=None,
                            lexical_rank=None,
                            lexical_score=None,
                            rrf_rank=None,
                            rrf_score=0.0,
                            rerank_score=None,
                            final_rank=len(selected_evidence) + 1,
                            parent_text=None,
                        )
                    )

    # Targeted activity & attachment-evidence expansion
    q_low = question.lower()
    target_subtypes: list[str] = []
    if any(tok in q_low for tok in ("deploy", "deployed", "deployment")):
        target_subtypes.append("github_deployment")
    if any(tok in q_low for tok in ("commit", "committed")):
        target_subtypes.append("github_commit")
    if any(
        tok in q_low
        for tok in (
            "screenshot",
            "attached",
            "attachment",
            "pdf",
            "docx",
            "csv",
            ".png",
            ".jpg",
            ".jpeg",
            ".txt",
            ".md",
            "word document",
        )
    ):
        target_subtypes.append("attachment_page")
    if target_subtypes and (
        not source_types or "github" in source_types or "jira" in source_types
    ):
        dep_stmt = (
            select(Chunk)
            .join(SourceRecord, SourceRecord.id == Chunk.record_id)
            .where(
                Chunk.workspace_id == workspace_id,
                Chunk.chunk_type.in_(target_subtypes),
                Chunk.is_parent.is_(False),
                Chunk.is_active.is_(True),
                Chunk.index_state == "ready",
                Chunk.access_scope_key.in_(scope_keys),
                SourceRecord.is_deleted.is_(False),
            )
            .order_by(Chunk.event_time.desc().nullslast(), Chunk.chunk_index.asc())
            .limit(30)
        )
        candidates = list(session.execute(dep_stmt).scalars().all())
        def _att_priority(c: Chunk) -> int:
            fname = str((c.source_locator or {}).get("filename") or "").lower()
            if not fname:
                return 2
            if fname in q_low:
                return 0
            ext = fname.rsplit(".", 1)[-1] if "." in fname else ""
            if ext and f" {ext}" in f" {q_low} " or (ext and ext in q_low.split()):
                return 0
            return 1

        candidates.sort(key=_att_priority)
        has_exact_match = any(_att_priority(c) == 0 for c in candidates)
        prioritized_extra: list[RerankedEvidence] = []
        for d_chunk in candidates:
            if has_exact_match and _att_priority(d_chunk) != 0:
                continue
            if len(prioritized_extra) >= 3:
                break
            norm_key = " ".join(d_chunk.raw_text.split())
            if norm_key in seen_texts:
                continue
            seen_texts.add(norm_key)
            prioritized_extra.append(
                RerankedEvidence(
                    chunk_id=d_chunk.id,
                    record_id=d_chunk.record_id,
                    parent_chunk_id=d_chunk.parent_chunk_id,
                    source_type=d_chunk.source_type,
                    chunk_type=d_chunk.chunk_type,
                    raw_text=d_chunk.raw_text,
                    embedding_text=d_chunk.embedding_text,
                    source_locator=d_chunk.source_locator or {},
                    entity_keys=tuple(d_chunk.entity_keys or ()),
                    dense_rank=None,
                    dense_score=None,
                    lexical_rank=None,
                    lexical_score=None,
                    rrf_rank=1,
                    rrf_score=0.0,
                    rerank_score=None,
                    final_rank=len(prioritized_extra) + 1,
                    parent_text=None,
                )
            )
        if prioritized_extra:
            selected_evidence = (prioritized_extra + selected_evidence)[:8]

    timings["total_ms"] = round((time.perf_counter() - t_total) * 1000, 2)

    diagnostics = RetrievalDiagnostics(
        route=routed.route,
        bypassed_retrieval=False,
        reranking_used=reranking_used,
        fallback_reason=fallback_reason,
        dense_candidates=[
            {
                "chunk_id": str(d["chunk_id"]),
                "source_type": d["source_type"],
                "rank": d["rank"],
                "similarity": d["score"],
                "excerpt": d["raw_text"][:140],
            }
            for d in dense_items
        ],
        lexical_candidates=[
            {
                "chunk_id": str(lx["chunk_id"]),
                "source_type": lx["source_type"],
                "rank": lx["rank"],
                "ts_rank_cd": lx["score"],
                "excerpt": lx["raw_text"][:140],
            }
            for lx in lexical_items
        ],
        rrf_candidates=[
            {
                "chunk_id": str(c.chunk_id),
                "source_type": c.source_type,
                "rrf_rank": c.rrf_rank,
                "rrf_score": round(c.rrf_score, 8),
                "dense_rank": c.dense_rank,
                "lexical_rank": c.lexical_rank,
            }
            for c in fused[:rerank_top_n]
        ],
        reranked_candidates=[
            {
                "chunk_id": str(ev.chunk_id),
                "source_type": ev.source_type,
                "final_rank": ev.final_rank,
                "rrf_rank": ev.rrf_rank,
                "rerank_logit": ev.rerank_score,
                "excerpt": ev.raw_text[:140],
            }
            for ev in selected_evidence
        ],
        timings_ms=timings,
    )

    return RetrievalResult(
        route=routed.route,
        exact_lookups=(),
        selected_evidence=tuple(selected_evidence),
        diagnostics=diagnostics,
    )
