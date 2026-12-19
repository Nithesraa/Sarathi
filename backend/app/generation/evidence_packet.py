"""Bounded, deduplicated evidence packet construction for LLM grounding."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.delivery.episodes import EpisodeView
from app.retrieval.pipeline import RetrievalResult


@dataclass(frozen=True)
class EvidencePacketItem:
    """Single authorized, sanitized evidence item assigned a server ID (E1, E2, ...)."""

    evidence_id: str
    source_type: str
    record_id: uuid.UUID
    revision_id: uuid.UUID
    chunk_id: uuid.UUID | None
    project_key: str
    issue_keys: tuple[str, ...]
    title: str
    excerpt: str
    timestamp: str | None
    source_locator: dict[str, Any]
    origin_url: str | None
    verification_state: str = "verified"


@dataclass
class EvidencePacket:
    """Bounded packet passed to the LLM (strips internal DB/ACL fields)."""

    workspace_id: str
    items: list[EvidencePacketItem] = field(default_factory=list)
    id_map: dict[str, EvidencePacketItem] = field(default_factory=dict)

    def render_prompt_block(self) -> str:
        """Render untrusted evidence items for the user prompt without internal secrets."""
        if not self.items:
            return "NO_AUTHORIZED_EVIDENCE_FOUND"
        blocks: list[str] = []
        for item in self.items:
            keys_str = ",".join(item.issue_keys) if item.issue_keys else "none"
            ts_str = item.timestamp or "unk"
            compact_excerpt = "\n".join(
                line.strip() for line in item.excerpt.splitlines() if line.strip()
            )
            loc = item.source_locator or {}
            file_info = ""
            if loc.get("filename"):
                pg = f" page={loc['page_number']}" if loc.get("page_number") else ""
                file_info = f" file={loc['filename']}{pg}"
            elif loc.get("path"):
                file_info = f" path={loc['path']}"
            blocks.append(
                f"[{item.evidence_id}] {item.source_type}/{item.project_key} "
                f"title={item.title!r}{file_info} "
                f"issues={keys_str} time={ts_str} ({item.verification_state})\n"
                f"{compact_excerpt}"
            )
        return "\n---\n".join(blocks)


def build_evidence_packet(
    *,
    workspace_id: str,
    retrieval: RetrievalResult,
    episodes: list[EpisodeView] | None = None,
    record_meta: dict[uuid.UUID, tuple[str, str, str | None, uuid.UUID | None]] | None = None,
    max_items: int = 8,
) -> EvidencePacket:
    """Deduplicate retrieved chunks + episode evidence into bounded E1..En items.

    `record_meta` maps record_id -> (project_key, title, origin_url, current_revision_id).
    """
    meta = record_meta or {}
    packet = EvidencePacket(workspace_id=workspace_id)
    seen_fingerprints: set[tuple[uuid.UUID, uuid.UUID, str]] = set()
    seen_by_rev: dict[tuple[uuid.UUID, uuid.UUID], list[str]] = {}
    counter = 0

    for ev in retrieval.selected_evidence:
        proj, title, orig_url, rev_id = meta.get(
            ev.record_id, ("PAY", ev.source_type.title(), None, None)
        )
        resolved_rev = rev_id or ev.record_id
        norm_text = " ".join(ev.raw_text.split())
        fp = (ev.record_id, resolved_rev, norm_text)
        if fp in seen_fingerprints:
            continue
        prev_texts = seen_by_rev.setdefault((ev.record_id, resolved_rev), [])
        if any(norm_text in existing for existing in prev_texts):
            continue
        prev_texts.append(norm_text)
        seen_fingerprints.add(fp)
        counter += 1
        eid = f"E{counter}"
        excerpt = ev.raw_text if len(ev.raw_text) <= 900 else ev.raw_text[:900]
        item = EvidencePacketItem(
            evidence_id=eid,
            source_type=ev.source_type,
            record_id=ev.record_id,
            revision_id=resolved_rev,
            chunk_id=ev.chunk_id,
            project_key=proj,
            issue_keys=ev.entity_keys,
            title=title,
            excerpt=excerpt,
            timestamp=None,
            source_locator=ev.source_locator,
            origin_url=orig_url,
        )
        packet.items.append(item)
        packet.id_map[eid] = item
        if len(packet.items) >= max_items:
            return packet

    # Enrich with structured episode evidence if slots remain
    for ep in episodes or []:
        for ep_ev in ep.evidence:
            rec_id = uuid.UUID(ep_ev["record_id"])
            rev_id = uuid.UUID(ep_ev["revision_id"])
            excerpt = str(ep_ev["excerpt"])
            fp = (rec_id, rev_id, " ".join(excerpt.split()))
            if fp in seen_fingerprints:
                continue
            seen_fingerprints.add(fp)
            counter += 1
            eid = f"E{counter}"
            proj, title, orig_url, _ = meta.get(
                rec_id, (ep.project_key, ep.title, None, None)
            )
            item = EvidencePacketItem(
                evidence_id=eid,
                source_type=ep_ev["source_type"],
                record_id=rec_id,
                revision_id=rev_id,
                chunk_id=None,
                project_key=proj,
                issue_keys=(ep.issue_key,),
                title=title,
                excerpt=excerpt,
                timestamp=ep_ev.get("event_time"),
                source_locator={"episode_role": ep_ev["role"], "issue_key": ep.issue_key},
                origin_url=orig_url,
                verification_state=ep.verification_state,
            )
            packet.items.append(item)
            packet.id_map[eid] = item
            if len(packet.items) >= max_items:
                return packet

    return packet
