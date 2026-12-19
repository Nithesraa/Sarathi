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


def chunk_jira_subrecord(
    *,
    workspace_id: str,
    project_key: str,
    record_id: uuid.UUID,
    revision_id: uuid.UUID,
    access_scope_key: str,
    raw_payload: dict[str, Any],
    normalized_text: str,
    budgeter: DualTokenizerBudgeter,
    is_synthetic: bool = False,
    event_time: datetime | None = None,
    target_tokens: int = 240,
) -> list[ChunkCandidate]:
    """Chunk Jira comment or extracted attachment sub-records preserving provenance & pages."""
    subtype = str(raw_payload.get("record_subtype") or "")
    issue_key = str(raw_payload.get("issue_key") or "UNKNOWN")
    source_url = raw_payload.get("source_url") or raw_payload.get("content_url")

    if subtype == "jira_comment":
        cid = str(raw_payload.get("comment_id") or "")
        author = str(raw_payload.get("author_name") or "Unknown")
        role = str(raw_payload.get("author_role") or "commenter")
        jsd_pub = raw_payload.get("jsd_public")
        prefix = (
            f"[Source: Jira Comment | Issue: {issue_key} | Comment: {cid} | "
            f"Author: {author} ({role})]"
        )
        locator = {
            "record_subtype": "jira_comment",
            "issue_key": issue_key,
            "comment_id": cid,
            "author_name": author,
            "author_role": role,
            "jsd_public": jsd_pub,
            "source_url": source_url,
            "timestamp": raw_payload.get("updated_at") or raw_payload.get("created_at"),
        }
        parent = build_candidate(
            workspace_id=workspace_id,
            project_key=project_key,
            source_type="jira",
            record_id=record_id,
            revision_id=revision_id,
            parent_chunk_id=None,
            chunk_type="comment_parent",
            chunk_index=0,
            technique="jira_comment_parent",
            raw_text=normalized_text,
            prefix=prefix,
            source_locator=locator,
            access_scope_key=access_scope_key,
            budgeter=budgeter,
            is_parent=True,
            is_synthetic=is_synthetic,
            event_time=event_time,
            extra_entity_keys=(issue_key,),
        )
        out: list[ChunkCandidate] = [parent]
        for idx, piece in enumerate(
            recursive_token_split(
                normalized_text,
                prefix=prefix,
                budgeter=budgeter,
                target_tokens=target_tokens,
                overlap_tokens=20,
            ),
            start=1,
        ):
            out.append(
                build_candidate(
                    workspace_id=workspace_id,
                    project_key=project_key,
                    source_type="jira",
                    record_id=record_id,
                    revision_id=revision_id,
                    parent_chunk_id=parent.id,
                    chunk_type="comment",
                    chunk_index=idx,
                    technique="jira_comment_chunk",
                    raw_text=piece,
                    prefix=prefix,
                    source_locator=locator,
                    access_scope_key=access_scope_key,
                    budgeter=budgeter,
                    is_parent=False,
                    is_synthetic=is_synthetic,
                    event_time=event_time,
                    extra_entity_keys=(issue_key,),
                )
            )
        return out

    # jira_attachment_extracted
    att_id = str(raw_payload.get("attachment_id") or "")
    comment_id = raw_payload.get("comment_id")
    filename = str(raw_payload.get("filename") or "attachment")
    att_is_synthetic = bool(raw_payload.get("is_synthetic", False))
    overall_method = str(raw_payload.get("extraction_method") or "native_text")
    parent_prefix = (
        f"[Source: Jira Attachment | Issue: {issue_key} | File: {filename} | "
        f"Attachment: {att_id} | Method: {overall_method}]"
    )
    parent_locator = {
        "record_subtype": "jira_attachment_extracted",
        "issue_key": issue_key,
        "comment_id": comment_id,
        "attachment_id": att_id,
        "filename": filename,
        "extraction_method": overall_method,
        "attachment_sha256": raw_payload.get("attachment_sha256"),
        "source_url": source_url,
    }
    parent = build_candidate(
        workspace_id=workspace_id,
        project_key=project_key,
        source_type="jira",
        record_id=record_id,
        revision_id=revision_id,
        parent_chunk_id=None,
        chunk_type="attachment_parent",
        chunk_index=0,
        technique="jira_attachment_parent",
        raw_text=normalized_text,
        prefix=parent_prefix,
        source_locator=parent_locator,
        access_scope_key=access_scope_key,
        budgeter=budgeter,
        is_parent=True,
        is_synthetic=att_is_synthetic,
        event_time=event_time,
        extra_entity_keys=(issue_key,),
    )
    out = [parent]
    child_idx = 0
    for page in raw_payload.get("pages") or []:
        page_num = int(page.get("page_number") or 1)
        page_method = str(page.get("extraction_method") or overall_method)
        conf = page.get("ocr_confidence")
        uncertainty = round(max(0.0, 100.0 - float(conf)), 2) if conf is not None else None
        page_text = str(page.get("text") or "").strip()
        if not page_text:
            continue
        page_prefix = (
            f"[Source: Jira Attachment | Issue: {issue_key} | File: {filename} | "
            f"Page: {page_num} | Method: {page_method}]"
        )
        page_locator = {
            **parent_locator,
            "page_number": page_num,
            "extraction_method": page_method,
            "ocr_confidence": conf,
            "ocr_uncertainty": uncertainty,
        }
        for piece in recursive_token_split(
            page_text,
            prefix=page_prefix,
            budgeter=budgeter,
            target_tokens=target_tokens,
            overlap_tokens=20,
        ):
            child_idx += 1
            out.append(
                build_candidate(
                    workspace_id=workspace_id,
                    project_key=project_key,
                    source_type="jira",
                    record_id=record_id,
                    revision_id=revision_id,
                    parent_chunk_id=parent.id,
                    chunk_type="attachment_page",
                    chunk_index=child_idx,
                    technique="jira_attachment_extraction",
                    raw_text=piece,
                    prefix=page_prefix,
                    source_locator=page_locator,
                    access_scope_key=access_scope_key,
                    budgeter=budgeter,
                    is_parent=False,
                    is_synthetic=att_is_synthetic,
                    event_time=event_time,
                    extra_entity_keys=(issue_key,),
                )
            )
    return out
