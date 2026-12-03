"""Reciprocal Rank Fusion (RRF) with one-based ranks and deterministic tie-breaking."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

RRF_K = 60


@dataclass(frozen=True)
class RankedCandidate:
    """Candidate merged across dense and lexical branches via RRF."""

    chunk_id: uuid.UUID
    record_id: uuid.UUID
    parent_chunk_id: uuid.UUID | None
    source_type: str
    chunk_type: str
    raw_text: str
    embedding_text: str
    source_locator: dict
    entity_keys: tuple[str, ...]
    dense_rank: int | None
    dense_score: float | None
    lexical_rank: int | None
    lexical_score: float | None
    rrf_score: float
    rrf_rank: int


def reciprocal_rank_fusion(
    dense_items: list[dict],
    lexical_items: list[dict],
    *,
    k: int = RRF_K,
) -> list[RankedCandidate]:
    """Merge dense and lexical candidates using RRF(d) = sum(1 / (60 + rank_i(d))).

    Uses 1-based ranks and deterministic tie-breaking:
    (-rrf_score, best_branch_rank, str(chunk_id)).
    """
    merged: dict[uuid.UUID, dict] = {}

    for item in dense_items:
        cid: uuid.UUID = item["chunk_id"]
        rank = int(item["rank"])
        if rank < 1:
            raise ValueError("RRF ranks must be 1-based")
        entry = merged.setdefault(
            cid,
            {
                "chunk_id": cid,
                "record_id": item["record_id"],
                "parent_chunk_id": item.get("parent_chunk_id"),
                "source_type": item["source_type"],
                "chunk_type": item["chunk_type"],
                "raw_text": item["raw_text"],
                "embedding_text": item["embedding_text"],
                "source_locator": item["source_locator"],
                "entity_keys": tuple(item.get("entity_keys") or ()),
                "dense_rank": None,
                "dense_score": None,
                "lexical_rank": None,
                "lexical_score": None,
                "rrf_score": 0.0,
            },
        )
        if entry["dense_rank"] is None:
            entry["dense_rank"] = rank
            entry["dense_score"] = float(item["score"])
            entry["rrf_score"] += 1.0 / (k + rank)

    for item in lexical_items:
        cid = item["chunk_id"]
        rank = int(item["rank"])
        if rank < 1:
            raise ValueError("RRF ranks must be 1-based")
        entry = merged.setdefault(
            cid,
            {
                "chunk_id": cid,
                "record_id": item["record_id"],
                "parent_chunk_id": item.get("parent_chunk_id"),
                "source_type": item["source_type"],
                "chunk_type": item["chunk_type"],
                "raw_text": item["raw_text"],
                "embedding_text": item["embedding_text"],
                "source_locator": item["source_locator"],
                "entity_keys": tuple(item.get("entity_keys") or ()),
                "dense_rank": None,
                "dense_score": None,
                "lexical_rank": None,
                "lexical_score": None,
                "rrf_score": 0.0,
            },
        )
        if entry["lexical_rank"] is None:
            entry["lexical_rank"] = rank
            entry["lexical_score"] = float(item["score"])
            entry["rrf_score"] += 1.0 / (k + rank)

    def _sort_key(row: dict) -> tuple[float, int, str]:
        best_rank = min(
            row["dense_rank"] if row["dense_rank"] is not None else 10**9,
            row["lexical_rank"] if row["lexical_rank"] is not None else 10**9,
        )
        return (-round(row["rrf_score"], 12), best_rank, str(row["chunk_id"]))

    ordered = sorted(merged.values(), key=_sort_key)
    return [
        RankedCandidate(**row, rrf_rank=idx)
        for idx, row in enumerate(ordered, start=1)
    ]
