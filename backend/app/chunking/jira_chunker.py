"""Source-aware Jira issue chunker separating current state, comments, and history."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.chunking.common import ChunkCandidate, build_candidate, recursive_token_split
from app.chunking.token_budget import DualTokenizerBudgeter
from app.normalization.parsers import adf_to_text, parse_iso_datetime


def chunk_jira_issue(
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
    target_tokens: int = 260,
) -> list[ChunkCandidate]:
    """Chunk a single Jira issue into parent + separate field, comment, and event chunks."""
    issue_key = str(raw_payload.get("issue_key") or "UNKNOWN")
    summary = str(raw_payload.get("summary") or "")
    status = str(raw_payload.get("status") or "Unknown")
    priority = str(raw_payload.get("priority") or "Unspecified")
    assignee = str(raw_payload.get("assignee") or "Unassigned")
    due_date = str(raw_payload.get("due_date") or "None")

    parent_prefix = f"[Source: Jira | Issue: {issue_key} | Project: {project_key} | Full Issue]"
    parent = build_candidate(
        workspace_id=workspace_id,
        project_key=project_key,
        source_type="jira",
        record_id=record_id,
        revision_id=revision_id,
        parent_chunk_id=None,
        chunk_type="issue_parent",
        chunk_index=0,
        technique="jira_issue_parent",
        raw_text=normalized_text,
        prefix=parent_prefix,
        source_locator={"issue_key": issue_key, "project_key": project_key},
        access_scope_key=access_scope_key,
        budgeter=budgeter,
        is_parent=True,
        is_synthetic=is_synthetic,
        event_time=event_time,
        extra_entity_keys=(issue_key,),
    )

    results: list[ChunkCandidate] = [parent]
    child_idx = 0

    # 1. Current issue fields + description + acceptance criteria + links (separate from history)
    if raw_payload.get("description_adf") is not None:
        desc_text = adf_to_text(raw_payload["description_adf"])
    else:
        desc_text = str(raw_payload.get("description_text") or "")

    links = raw_payload.get("issue_links") or []
    link_text = "\n".join(
        f"- {lnk.get('type', 'relates to')} {lnk.get('target_key', '')}".strip()
        for lnk in links
    )
    field_parts = [
        f"Issue: {issue_key} — {summary}",
        f"Current Status: {status} | Priority: {priority} | Assignee: {assignee} | Due: {due_date}",
    ]
    if desc_text:
        field_parts.append(f"Description:\n{desc_text}")
    if link_text:
        field_parts.append(f"Linked Dependencies:\n{link_text}")

    field_body = "\n\n".join(field_parts)
    field_prefix = (
        f"[Source: Jira | Issue: {issue_key} | Type: Current State & Description]"
    )
    for piece in recursive_token_split(
        field_body,
        prefix=field_prefix,
        budgeter=budgeter,
        target_tokens=target_tokens,
        overlap_tokens=30,
    ):
        child_idx += 1
        results.append(
            build_candidate(
                workspace_id=workspace_id,
                project_key=project_key,
                source_type="jira",
                record_id=record_id,
                revision_id=revision_id,
                parent_chunk_id=parent.id,
                chunk_type="issue_field",
                chunk_index=child_idx,
                technique="jira_field_boundary",
                raw_text=piece,
                prefix=field_prefix,
                source_locator={"issue_key": issue_key, "section": "fields"},
                access_scope_key=access_scope_key,
                budgeter=budgeter,
                is_parent=False,
                is_synthetic=is_synthetic,
                event_time=event_time,
                extra_entity_keys=(issue_key,),
            )
        )

    # 2. Comments (each comment preserves comment_id, author, timestamp)
    for c in raw_payload.get("comments") or []:
        c_id = str(c.get("comment_id") or "")
        c_author = str(c.get("author") or "Unknown")
        c_time_str = str(c.get("created_at") or "")
        c_body = str(c.get("body") or "").strip()
        if not c_body:
            continue
        c_prefix = (
            f"[Source: Jira | Issue: {issue_key} | Comment: {c_id} | "
            f"Author: {c_author} | Time: {c_time_str}]"
        )
        c_dt = parse_iso_datetime(c_time_str) or event_time
        for piece in recursive_token_split(
            c_body,
            prefix=c_prefix,
            budgeter=budgeter,
            target_tokens=target_tokens,
            overlap_tokens=30,
        ):
            child_idx += 1
            results.append(
                build_candidate(
                    workspace_id=workspace_id,
                    project_key=project_key,
                    source_type="jira",
                    record_id=record_id,
                    revision_id=revision_id,
                    parent_chunk_id=parent.id,
                    chunk_type="comment",
                    chunk_index=child_idx,
                    technique="jira_comment_boundary",
                    raw_text=piece,
                    prefix=c_prefix,
                    source_locator={"issue_key": issue_key, "comment_id": c_id},
                    access_scope_key=access_scope_key,
                    budgeter=budgeter,
                    is_parent=False,
                    is_synthetic=is_synthetic,
                    event_time=c_dt,
                    extra_entity_keys=(issue_key,),
                )
            )

    # 3. Historical changelog events (kept strictly separate from current state)
    changelog = raw_payload.get("changelog") or []
    if changelog:
        ev_lines = []
        ev_ids = []
        latest_ev_dt = event_time
        for chg in changelog:
            ev_id = str(chg.get("event_id") or "")
            ev_ids.append(ev_id)
            ev_time_str = str(chg.get("created_at") or "")
            dt = parse_iso_datetime(ev_time_str)
            if dt is not None:
                latest_ev_dt = dt
            ev_lines.append(
                f"[{ev_time_str}] {chg.get('author', 'Unknown')} changed "
                f"{chg.get('field', 'field')}: {chg.get('from_value', '')} -> "
                f"{chg.get('to_value', '')} (event {ev_id})"
            )
        ev_prefix = f"[Source: Jira | Issue: {issue_key} | Type: Historical Changelog]"
        for piece in recursive_token_split(
            "\n".join(ev_lines),
            prefix=ev_prefix,
            budgeter=budgeter,
            target_tokens=target_tokens,
            overlap_tokens=0,
        ):
            child_idx += 1
            results.append(
                build_candidate(
                    workspace_id=workspace_id,
                    project_key=project_key,
                    source_type="jira",
                    record_id=record_id,
                    revision_id=revision_id,
                    parent_chunk_id=parent.id,
                    chunk_type="event",
                    chunk_index=child_idx,
                    technique="jira_event_boundary",
                    raw_text=piece,
                    prefix=ev_prefix,
                    source_locator={"issue_key": issue_key, "event_ids": ev_ids},
                    access_scope_key=access_scope_key,
                    budgeter=budgeter,
                    is_parent=False,
                    is_synthetic=is_synthetic,
                    event_time=latest_ev_dt,
                    extra_entity_keys=(issue_key,),
                )
            )

    return results
