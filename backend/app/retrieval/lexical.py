"""PostgreSQL full-text search query builder (ts_rank_cd, explicitly NOT BM25)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.storage.models import Chunk, SourceRecord, SourceRevision

STOP_WORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "but", "by", "did", "do",
        "does", "even", "for", "from", "had", "has", "have", "how", "i", "in",
        "is", "it", "its", "of", "on", "or", "say", "says", "that", "the",
        "their", "them", "then", "there", "these", "they", "this", "though",
        "to", "was", "were", "what", "when", "where", "which", "who", "why",
        "will", "with", "would",
    }
)

ISSUE_KEY_RE = re.compile(r"\b[A-Z]{2,10}-\d+\b")
TOKEN_SANITIZE_RE = re.compile(r"[A-Za-z0-9_]+")
QUOTED_PHRASE_RE = re.compile(r'"([^"]+)"')


@dataclass(frozen=True)
class LexicalQueryPlan:
    """Sanitized lexical query components for PostgreSQL to_tsquery."""

    identifiers: tuple[str, ...]
    keywords: tuple[str, ...]
    phrases: tuple[str, ...]
    strict_tsquery: str | None
    relaxed_tsquery: str | None


@dataclass(frozen=True)
class LexicalCandidate:
    """Authorized PostgreSQL FTS candidate with 1-based rank and ts_rank_cd score."""

    chunk_id: uuid.UUID
    record_id: uuid.UUID
    parent_chunk_id: uuid.UUID | None
    source_type: str
    chunk_type: str
    raw_text: str
    embedding_text: str
    rank_score: float
    rank: int
    source_locator: dict
    entity_keys: tuple[str, ...]


def build_lexical_query_plan(question: str) -> LexicalQueryPlan:
    """Extract identifiers, phrases, and non-stopword keywords safely for to_tsquery."""
    identifiers = tuple(dict.fromkeys(ISSUE_KEY_RE.findall(question)))
    phrases = tuple(
        p.strip() for p in QUOTED_PHRASE_RE.findall(question) if TOKEN_SANITIZE_RE.search(p)
    )

    # Strip quoted phrases and extract safe alphanumeric lexemes
    unquoted = QUOTED_PHRASE_RE.sub(" ", question)
    raw_tokens = TOKEN_SANITIZE_RE.findall(unquoted)
    keywords: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        low = tok.lower()
        if low in STOP_WORDS or len(low) < 2:
            continue
        if low not in seen:
            seen.add(low)
            keywords.append(low)

    if not keywords and not identifiers and not phrases:
        return LexicalQueryPlan(
            identifiers=(),
            keywords=(),
            phrases=(),
            strict_tsquery=None,
            relaxed_tsquery=None,
        )

    strict_terms = [k for k in keywords[:5]]
    strict_tsq = " & ".join(strict_terms) if strict_terms else None

    or_parts: list[str] = list(keywords)
    for ident in identifiers:
        ident_lex = ident.lower()
        if ident_lex not in or_parts:
            or_parts.append(ident_lex)
    for phrase in phrases:
        words = [
            w.lower()
            for w in TOKEN_SANITIZE_RE.findall(phrase)
            if w.lower() not in STOP_WORDS
        ]
        if len(words) >= 2:
            or_parts.append("(" + " <-> ".join(words) + ")")
        elif words:
            or_parts.append(words[0])

    relaxed_tsq = " | ".join(or_parts) if or_parts else None
    return LexicalQueryPlan(
        identifiers=identifiers,
        keywords=tuple(keywords),
        phrases=phrases,
        strict_tsquery=strict_tsq,
        relaxed_tsquery=relaxed_tsq,
    )


def lexical_search(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    question: str,
    source_types: tuple[str, ...] | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = 20,
) -> tuple[list[LexicalCandidate], LexicalQueryPlan]:
    """Run strict-then-relaxed PostgreSQL FTS (ts_rank_cd) + exact entity_keys boost."""
    plan = build_lexical_query_plan(question)
    if not plan.relaxed_tsquery and not plan.identifiers:
        return [], plan

    base_filters = [
        Chunk.workspace_id == workspace_id,
        Chunk.access_scope_key.in_(scope_keys),
        Chunk.is_parent.is_(False),
        Chunk.is_active.is_(True),
        Chunk.index_state == "ready",
        SourceRecord.is_deleted.is_(False),
        SourceRevision.is_active.is_(True),
        SourceRevision.is_tombstone.is_(False),
    ]
    if source_types:
        base_filters.append(Chunk.source_type.in_(source_types))
    if date_from is not None:
        base_filters.append(Chunk.event_time >= date_from)
    if date_to is not None:
        base_filters.append(Chunk.event_time <= date_to)

    def _run_tsq(tsq_expr: str | None) -> list[tuple[Chunk, float]]:
        if not tsq_expr:
            return []
        tsq_en = func.to_tsquery("english", tsq_expr)
        tsq_simple = func.to_tsquery("simple", tsq_expr)
        rank_expr = func.ts_rank_cd(Chunk.search_vector, tsq_en, 32) + func.ts_rank_cd(
            Chunk.search_vector_simple, tsq_simple, 32
        )
        match_clauses = [
            Chunk.search_vector.op("@@")(tsq_en),
            Chunk.search_vector_simple.op("@@")(tsq_simple),
        ]
        if plan.identifiers:
            match_clauses.append(Chunk.entity_keys.overlap(list(plan.identifiers)))

        stmt = (
            select(Chunk, rank_expr.label("rank_score"))
            .join(SourceRecord, SourceRecord.id == Chunk.record_id)
            .join(SourceRevision, SourceRevision.id == Chunk.revision_id)
            .where(*base_filters, or_(*match_clauses))
            .order_by(rank_expr.desc(), Chunk.id.asc())
            .limit(limit)
        )
        return [(row[0], float(row[1])) for row in session.execute(stmt).all()]

    rows: list[tuple[Chunk, float]] = []
    if plan.strict_tsquery and len(plan.keywords) <= 4:
        rows = _run_tsq(plan.strict_tsquery)
    if len(rows) < 3 and plan.relaxed_tsquery:
        rows = _run_tsq(plan.relaxed_tsquery)

    candidates = [
        LexicalCandidate(
            chunk_id=ch.id,
            record_id=ch.record_id,
            parent_chunk_id=ch.parent_chunk_id,
            source_type=ch.source_type,
            chunk_type=ch.chunk_type,
            raw_text=ch.raw_text,
            embedding_text=ch.embedding_text,
            rank_score=score,
            rank=idx,
            source_locator=ch.source_locator,
            entity_keys=tuple(ch.entity_keys),
        )
        for idx, (ch, score) in enumerate(rows, start=1)
    ]
    return candidates, plan
