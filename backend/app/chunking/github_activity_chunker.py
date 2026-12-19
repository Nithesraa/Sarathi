"""Commit-aware, PR-aware, and event-based chunker for GitHub delivery activity."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.chunking.common import ChunkCandidate, build_candidate, recursive_token_split
from app.chunking.token_budget import DualTokenizerBudgeter

GITHUB_ACTIVITY_SUBTYPES = frozenset(
    {
        "github_commit",
        "github_pr",
        "github_workflow",
        "github_check",
        "github_deployment",
    }
)


def chunk_github_activity(
    *,
    workspace_id: str,
    project_key: str,
    record_id: uuid.UUID,
    revision_id: uuid.UUID,
    access_scope_key: str,
    raw_payload: dict[str, Any],
    normalized_text: str,
    budgeter: DualTokenizerBudgeter,
    is_synthetic: bool = True,
    event_time: datetime | None = None,
    target_tokens: int = 280,
    overlap_tokens: int = 40,
) -> list[ChunkCandidate]:
    """Chunk GitHub commits, PRs, workflows, checks, and deployments into parent + children."""
    subtype = str(raw_payload.get("record_subtype") or "github_activity")
    repo = str(raw_payload.get("repository") or "unknown-repo")
    sha = str(
        raw_payload.get("sha")
        or raw_payload.get("head_sha")
        or raw_payload.get("merge_commit_sha")
        or ""
    )
    env = raw_payload.get("environment")
    source_url = raw_payload.get("source_url")

    locator: dict[str, Any] = {
        "record_subtype": subtype,
        "repository": repo,
    }
    if sha:
        locator["sha"] = sha
    if env:
        locator["environment"] = str(env)
    if source_url:
        locator["source_url"] = str(source_url)
    if raw_payload.get("pr_number") is not None:
        locator["pr_number"] = int(raw_payload["pr_number"])
    if raw_payload.get("run_id"):
        locator["run_id"] = str(raw_payload["run_id"])
    if raw_payload.get("deployment_id"):
        locator["deployment_id"] = str(raw_payload["deployment_id"])

    prefix = f"[GitHub {subtype} | {project_key} | {repo}]"
    if sha:
        prefix = f"[GitHub {subtype} | {project_key} | {repo} | sha={sha[:8]}]"

    parent = build_candidate(
        workspace_id=workspace_id,
        project_key=project_key,
        source_type="github",
        record_id=record_id,
        revision_id=revision_id,
        parent_chunk_id=None,
        chunk_type=f"{subtype}_parent",
        chunk_index=0,
        technique="github_activity_parent",
        raw_text=normalized_text,
        prefix=prefix,
        source_locator=locator,
        access_scope_key=access_scope_key,
        budgeter=budgeter,
        is_parent=True,
        is_synthetic=is_synthetic,
        event_time=event_time,
    )

    pieces = recursive_token_split(
        normalized_text,
        prefix=prefix,
        budgeter=budgeter,
        target_tokens=target_tokens,
        overlap_tokens=overlap_tokens,
    )
    children: list[ChunkCandidate] = []
    for idx, piece in enumerate(pieces, start=1):
        children.append(
            build_candidate(
                workspace_id=workspace_id,
                project_key=project_key,
                source_type="github",
                record_id=record_id,
                revision_id=revision_id,
                parent_chunk_id=parent.id,
                chunk_type=subtype,
                chunk_index=idx,
                technique="github_activity_event",
                raw_text=piece,
                prefix=prefix,
                source_locator=locator,
                access_scope_key=access_scope_key,
                budgeter=budgeter,
                is_parent=False,
                is_synthetic=is_synthetic,
                event_time=event_time,
            )
        )
    return [parent, *children]
