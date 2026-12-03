"""Shared chunking data structures, entity extraction, and token-aware recursive splitting."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.chunking.token_budget import DualTokenizerBudgeter
from app.storage.ids import deterministic_chunk_id, sha256_text

CHUNKING_VERSION = "v1"
ISSUE_KEY_RE = re.compile(r"\b[A-Z]{2,10}-\d+\b")


@dataclass(frozen=True)
class ChunkCandidate:
    """Canonical chunk ready for PostgreSQL persistence."""

    id: uuid.UUID
    workspace_id: str
    project_key: str
    source_type: str
    record_id: uuid.UUID
    revision_id: uuid.UUID
    parent_chunk_id: uuid.UUID | None
    chunk_type: str
    chunk_index: int
    technique: str
    raw_text: str
    embedding_text: str
    token_count: int
    source_locator: dict[str, Any]
    entity_keys: tuple[str, ...]
    access_scope_key: str
    content_hash: str
    chunking_version: str = CHUNKING_VERSION
    is_parent: bool = False
    is_synthetic: bool = True
    event_time: datetime | None = None
    index_state: str = "pending"
    metadata: dict[str, Any] = field(default_factory=dict)


def extract_entity_keys(text: str) -> tuple[str, ...]:
    """Extract sorted unique issue/entity keys (e.g., PAY-104) from text."""
    return tuple(sorted(set(ISSUE_KEY_RE.findall(text))))


def make_chunk_id(
    *,
    workspace_id: str,
    source_type: str,
    record_id: uuid.UUID,
    revision_id: uuid.UUID,
    chunk_index: int,
    span_key: str,
) -> uuid.UUID:
    """Deterministic UUIDv5 for a chunk."""
    return deterministic_chunk_id(
        workspace_id, source_type, record_id, revision_id, chunk_index, span_key
    )


def recursive_token_split(
    text: str,
    *,
    prefix: str,
    budgeter: DualTokenizerBudgeter,
    target_tokens: int,
    max_tokens: int | None = None,
    overlap_tokens: int = 40,
) -> list[str]:
    """Split text into token-bounded pieces without ever truncating evidence.

    Always accounts for `prefix` + special tokens using `budgeter.fits_limits`.
    """
    effective_max = min(
        max_tokens or budgeter.budget.effective_max_tokens,
        budgeter.budget.effective_max_tokens,
    )
    cleaned = text.strip()
    if not cleaned:
        return []

    full_candidate = f"{prefix}\n{cleaned}" if prefix else cleaned
    if budgeter.count_for_chunk(full_candidate) <= effective_max and budgeter.fits_limits(
        full_candidate
    ):
        return [cleaned]

    # Split hierarchically: paragraphs -> lines -> sentences -> words
    units = _split_by_hierarchy(cleaned)
    chunks: list[str] = []
    current: list[str] = []

    for unit in units:
        candidate_body = "\n".join([*current, unit]).strip()
        candidate_full = f"{prefix}\n{candidate_body}" if prefix else candidate_body
        if (
            current
            and (
                budgeter.count_for_chunk(candidate_full) > effective_max
                or not budgeter.fits_limits(candidate_full)
                or (
                    budgeter.count_for_chunk(candidate_full) >= target_tokens
                    and len(current) >= 1
                )
            )
        ):
            chunks.append("\n".join(current).strip())
            # Compute token-aware overlap from the end of `current`
            overlap_items: list[str] = []
            if overlap_tokens > 0:
                for prev in reversed(current):
                    test_ov = "\n".join([prev, *overlap_items]).strip()
                    if budgeter.count_for_chunk(test_ov) <= overlap_tokens:
                        overlap_items.insert(0, prev)
                    else:
                        break
            current = [*overlap_items, unit]
            # Verify overlap + unit still fits; if not, drop overlap
            ov_full = (
                f"{prefix}\n{' '.join(current)}" if prefix else "\n".join(current)
            )
            if not budgeter.fits_limits(ov_full) or (
                budgeter.count_for_chunk(ov_full) > effective_max
            ):
                current = [unit]
        else:
            current.append(unit)

        # If a single unit itself exceeds effective_max, split it by words immediately
        single_body = "\n".join(current).strip()
        single_full = f"{prefix}\n{single_body}" if prefix else single_body
        if budgeter.count_for_chunk(single_full) > effective_max or not budgeter.fits_limits(
            single_full
        ):
            if len(current) > 1:
                last = current.pop()
                chunks.append("\n".join(current).strip())
                current = [last]
            # Split oversized single unit by words
            word_pieces = _split_by_words(current[0], prefix, budgeter, effective_max)
            chunks.extend(word_pieces[:-1])
            current = [word_pieces[-1]] if word_pieces else []

    if current:
        tail = "\n".join(current).strip()
        if tail:
            chunks.append(tail)

    return [c for c in chunks if c]


def _split_by_hierarchy(text: str) -> list[str]:
    """Split text into paragraphs, further subdividing long paragraphs into lines/sentences."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(paragraphs) > 1:
        return paragraphs
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) > 1:
        return lines
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    return sentences if len(sentences) > 1 else [text]


def _split_by_words(
    text: str,
    prefix: str,
    budgeter: DualTokenizerBudgeter,
    effective_max: int,
) -> list[str]:
    """Last-resort word-boundary split guaranteeing every piece fits effective_max."""
    words = text.split()
    pieces: list[str] = []
    buf: list[str] = []
    for word in words:
        trial = " ".join([*buf, word])
        full = f"{prefix}\n{trial}" if prefix else trial
        if buf and (
            budgeter.count_for_chunk(full) > effective_max or not budgeter.fits_limits(full)
        ):
            pieces.append(" ".join(buf))
            buf = [word]
        else:
            buf.append(word)
    if buf:
        pieces.append(" ".join(buf))
    return pieces


def build_candidate(
    *,
    workspace_id: str,
    project_key: str,
    source_type: str,
    record_id: uuid.UUID,
    revision_id: uuid.UUID,
    parent_chunk_id: uuid.UUID | None,
    chunk_type: str,
    chunk_index: int,
    technique: str,
    raw_text: str,
    prefix: str,
    source_locator: dict[str, Any],
    access_scope_key: str,
    budgeter: DualTokenizerBudgeter,
    is_parent: bool = False,
    is_synthetic: bool = True,
    event_time: datetime | None = None,
    extra_entity_keys: tuple[str, ...] = (),
) -> ChunkCandidate:
    """Construct a ChunkCandidate with deterministic ID, hash, and token count."""
    embedding_text = f"{prefix}\n{raw_text}".strip() if prefix else raw_text.strip()
    token_count = budgeter.count_for_chunk(embedding_text)
    if not is_parent and not budgeter.fits_limits(embedding_text):
        raise ValueError(
            f"Child chunk ({token_count} tokens) exceeds Profile C limits for {source_type}"
        )
    entities = tuple(sorted(set(extract_entity_keys(embedding_text)) | set(extra_entity_keys)))
    span_key = f"{'parent' if is_parent else 'child'}:{chunk_type}:{chunk_index}"
    cid = make_chunk_id(
        workspace_id=workspace_id,
        source_type=source_type,
        record_id=record_id,
        revision_id=revision_id,
        chunk_index=chunk_index,
        span_key=span_key,
    )
    return ChunkCandidate(
        id=cid,
        workspace_id=workspace_id,
        project_key=project_key,
        source_type=source_type,
        record_id=record_id,
        revision_id=revision_id,
        parent_chunk_id=parent_chunk_id,
        chunk_type=chunk_type,
        chunk_index=chunk_index,
        technique=technique,
        raw_text=raw_text.strip(),
        embedding_text=embedding_text,
        token_count=token_count,
        source_locator=source_locator,
        entity_keys=entities,
        access_scope_key=access_scope_key,
        content_hash=sha256_text(embedding_text),
        is_parent=is_parent,
        is_synthetic=is_synthetic,
        event_time=event_time,
    )
