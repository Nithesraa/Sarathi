"""Source-aware Microsoft Teams thread + temporal chunker."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.chunking.common import ChunkCandidate, build_candidate, recursive_token_split
from app.chunking.token_budget import DualTokenizerBudgeter
from app.normalization.parsers import parse_iso_datetime


def _format_msg(msg: dict[str, Any]) -> str:
    msg_id = msg["message_id"]
    reply_to = msg.get("reply_to_id")
    author = msg.get("author", "Unknown")
    created_at = msg.get("created_at", "")
    edited_note = " [edited]" if msg.get("edited_at") else ""
    reply_note = f" (reply to {reply_to})" if reply_to else ""
    return f"[{created_at}] {author} ({msg_id}{reply_note}){edited_note}: {msg['text']}"


def chunk_teams_conversation(
    *,
    workspace_id: str,
    project_key: str,
    record_id: uuid.UUID,
    revision_id: uuid.UUID,
    access_scope_key: str,
    raw_payload: dict[str, Any],
    normalized_text: str,
    budgeter: DualTokenizerBudgeter,
    gap_minutes: int = 30,
    is_synthetic: bool = True,
    event_time: datetime | None = None,
    target_tokens: int = 240,
) -> list[ChunkCandidate]:
    """Chunk a Teams conversation preserving threads, delayed replies, and temporal gaps."""
    conv_id = str(raw_payload.get("conversation_id") or "unknown-conv")
    channel_name = str(raw_payload.get("channel_name") or conv_id)
    all_msgs = list(raw_payload.get("normalized_messages") or [])

    # Never include soft-deleted messages as substantive evidence
    substantive = [m for m in all_msgs if not m.get("is_deleted", False) and m.get("text")]

    parent_text = "\n".join(_format_msg(m) for m in substantive) or normalized_text
    parent_prefix = f"[Source: Teams | Channel: #{channel_name} | Conversation: {conv_id}]"
    parent = build_candidate(
        workspace_id=workspace_id,
        project_key=project_key,
        source_type="teams",
        record_id=record_id,
        revision_id=revision_id,
        parent_chunk_id=None,
        chunk_type="conversation_parent",
        chunk_index=0,
        technique="teams_conversation_parent",
        raw_text=parent_text,
        prefix=parent_prefix,
        source_locator={
            "conversation_id": conv_id,
            "channel_name": channel_name,
            "message_ids": [m["message_id"] for m in substantive],
        },
        access_scope_key=access_scope_key,
        budgeter=budgeter,
        is_parent=True,
        is_synthetic=is_synthetic,
        event_time=event_time,
    )

    if not substantive:
        return [parent]

    # Map each message to its thread root (following reply_to_id chains)
    by_id = {m["message_id"]: m for m in substantive}

    def find_root(mid: str) -> str:
        cur = mid
        seen: set[str] = set()
        while cur in by_id and cur not in seen:
            seen.add(cur)
            parent_id = by_id[cur].get("reply_to_id")
            if parent_id and parent_id in by_id:
                cur = parent_id
            else:
                break
        return cur

    # Group explicit threads together (keeping delayed replies attached to their root!)
    thread_groups: dict[str, list[dict[str, Any]]] = {}
    unthreaded: list[dict[str, Any]] = []
    has_replies = {find_root(m["message_id"]) for m in substantive if m.get("reply_to_id")}

    for msg in substantive:
        root = find_root(msg["message_id"])
        if root in has_replies:
            thread_groups.setdefault(root, []).append(msg)
        else:
            unthreaded.append(msg)

    # Group unthreaded messages by temporal gap (default 30 min)
    temporal_groups: list[list[dict[str, Any]]] = []
    for msg in unthreaded:
        dt = parse_iso_datetime(msg.get("created_at"))
        if not temporal_groups:
            temporal_groups.append([msg])
            continue
        prev_dt = parse_iso_datetime(temporal_groups[-1][-1].get("created_at"))
        if dt and prev_dt and (dt - prev_dt).total_seconds() > gap_minutes * 60:
            temporal_groups.append([msg])
        else:
            temporal_groups[-1].append(msg)

    # Order all groups chronologically by their first message
    grouped: list[tuple[str, list[dict[str, Any]]]] = [
        ("teams_thread", grp) for grp in thread_groups.values()
    ] + [("teams_temporal", grp) for grp in temporal_groups]
    grouped.sort(key=lambda g: str(g[1][0].get("created_at") or ""))

    results: list[ChunkCandidate] = [parent]
    child_idx = 0

    for technique, msgs in grouped:
        authors = sorted({str(m.get("author", "Unknown")) for m in msgs})
        msg_ids = [str(m["message_id"]) for m in msgs]
        prefix = (
            f"[Source: Teams | Channel: #{channel_name} | Conv: {conv_id} | "
            f"Messages: {','.join(msg_ids)} | Authors: {', '.join(authors)}]"
        )
        group_text = "\n".join(_format_msg(m) for m in msgs)
        pieces = recursive_token_split(
            group_text,
            prefix=prefix,
            budgeter=budgeter,
            target_tokens=target_tokens,
            overlap_tokens=30,
        )
        applied_tech = technique if len(pieces) == 1 else f"{technique}_recursive"
        latest_dt = parse_iso_datetime(msgs[-1].get("created_at")) or event_time

        for piece in pieces:
            child_idx += 1
            results.append(
                build_candidate(
                    workspace_id=workspace_id,
                    project_key=project_key,
                    source_type="teams",
                    record_id=record_id,
                    revision_id=revision_id,
                    parent_chunk_id=parent.id,
                    chunk_type="discussion",
                    chunk_index=child_idx,
                    technique=applied_tech,
                    raw_text=piece,
                    prefix=prefix,
                    source_locator={
                        "conversation_id": conv_id,
                        "channel_name": channel_name,
                        "message_ids": msg_ids,
                        "authors": authors,
                    },
                    access_scope_key=access_scope_key,
                    budgeter=budgeter,
                    is_parent=False,
                    is_synthetic=is_synthetic,
                    event_time=latest_dt,
                )
            )

    return results
