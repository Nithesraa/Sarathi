"""Deterministic entity extraction and workspace/project-aware cross-source linking."""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.storage.ids import SARATHI_NAMESPACE
from app.storage.models import (
    Entity,
    EntityLink,
    JiraIssueState,
    SourceRecord,
    SourceRevision,
)

ISSUE_KEY_RE = re.compile(r"\b([A-Z]{2,10}-\d+)\b")


@dataclass
class LinkingOutcome:
    """Measured counts from deterministic entity extraction and linking."""

    workspace_id: str
    entities_by_source: dict[str, int] = field(
        default_factory=lambda: {"github": 0, "teams": 0, "jira": 0}
    )
    verified_links: int = 0
    unverified_candidates: int = 0
    cross_source_links: int = 0
    elapsed_ms: float = 0.0


def _det_entity_id(workspace_id: str, entity_type: str, canonical_key: str) -> uuid.UUID:
    return uuid.uuid5(
        SARATHI_NAMESPACE, f"entity:{workspace_id}:{entity_type}:{canonical_key}"
    )


def _det_link_id(
    workspace_id: str,
    src_id: uuid.UUID,
    tgt_id: uuid.UUID,
    rel_type: str,
    ev_rec_id: uuid.UUID,
) -> uuid.UUID:
    return uuid.uuid5(
        SARATHI_NAMESPACE,
        f"link:{workspace_id}:{src_id}:{tgt_id}:{rel_type}:{ev_rec_id}",
    )


def _get_or_create_entity(
    session: Session,
    *,
    workspace_id: str,
    entity_type: str,
    canonical_key: str,
    display_name: str,
    project_key: str,
    source_type: str,
    access_scope_key: str,
    record_id: uuid.UUID | None = None,
    revision_id: uuid.UUID | None = None,
    metadata: dict | None = None,
) -> tuple[Entity, bool]:
    existing = session.execute(
        select(Entity).where(
            Entity.workspace_id == workspace_id,
            Entity.entity_type == entity_type,
            Entity.canonical_key == canonical_key,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False

    ent = Entity(
        id=_det_entity_id(workspace_id, entity_type, canonical_key),
        workspace_id=workspace_id,
        entity_type=entity_type,
        canonical_key=canonical_key,
        display_name=display_name,
        project_key=project_key,
        source_type=source_type,
        record_id=record_id,
        revision_id=revision_id,
        access_scope_key=access_scope_key,
        entity_metadata=metadata or {},
    )
    session.add(ent)
    session.flush()
    return ent, True


def _add_link_if_new(
    session: Session,
    *,
    workspace_id: str,
    source_entity: Entity,
    target_entity: Entity,
    relationship_type: str,
    verification_state: str,
    evidence_record_id: uuid.UUID,
    evidence_revision_id: uuid.UUID,
    access_scope_key: str,
    evidence_excerpt: str,
) -> bool:
    existing = session.execute(
        select(EntityLink).where(
            EntityLink.workspace_id == workspace_id,
            EntityLink.source_entity_id == source_entity.id,
            EntityLink.target_entity_id == target_entity.id,
            EntityLink.relationship_type == relationship_type,
            EntityLink.evidence_record_id == evidence_record_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False

    session.add(
        EntityLink(
            id=_det_link_id(
                workspace_id,
                source_entity.id,
                target_entity.id,
                relationship_type,
                evidence_record_id,
            ),
            workspace_id=workspace_id,
            source_entity_id=source_entity.id,
            target_entity_id=target_entity.id,
            relationship_type=relationship_type,
            verification_state=verification_state,
            evidence_record_id=evidence_record_id,
            evidence_revision_id=evidence_revision_id,
            access_scope_key=access_scope_key,
            evidence_excerpt=evidence_excerpt[:500],
        )
    )
    session.flush()
    return True


def extract_and_link_workspace_entities(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
) -> LinkingOutcome:
    """Recompute deterministic entities and verified cross-source links under RLS."""
    t0 = time.perf_counter()
    outcome = LinkingOutcome(workspace_id=workspace_id)

    # Clear existing links & entities for authorized scopes so edits/deletions recompute cleanly
    session.execute(
        delete(EntityLink).where(
            EntityLink.workspace_id == workspace_id,
            EntityLink.access_scope_key.in_(scope_keys),
        )
    )
    session.execute(
        delete(Entity).where(
            Entity.workspace_id == workspace_id,
            Entity.access_scope_key.in_(scope_keys),
        )
    )
    session.flush()

    rows = session.execute(
        select(SourceRecord, SourceRevision)
        .join(SourceRevision, SourceRevision.id == SourceRecord.current_revision_id)
        .where(
            SourceRecord.workspace_id == workspace_id,
            SourceRecord.access_scope_key.in_(scope_keys),
            SourceRecord.is_deleted.is_(False),
            SourceRevision.is_active.is_(True),
            SourceRevision.is_tombstone.is_(False),
        )
        .order_by(SourceRecord.source_type, SourceRecord.external_id)
    ).all()

    # Pass 1: Register Jira issue entities and source record entities
    jira_entities: dict[str, tuple[Entity, JiraIssueState]] = {}
    jira_states = {
        j.record_id: j
        for j in session.execute(
            select(JiraIssueState).where(JiraIssueState.workspace_id == workspace_id)
        )
        .scalars()
        .all()
    }

    record_entities: dict[uuid.UUID, Entity] = {}
    for rec, rev in rows:
        if rec.source_type == "jira" and rec.id in jira_states:
            js = jira_states[rec.id]
            ent, _ = _get_or_create_entity(
                session,
                workspace_id=workspace_id,
                entity_type="issue",
                canonical_key=js.issue_key,
                display_name=f"{js.issue_key}: {js.summary}",
                project_key=js.project_key,
                source_type="jira",
                access_scope_key=rec.access_scope_key,
                record_id=rec.id,
                revision_id=rev.id,
                metadata={"status": js.status, "assignee": js.assignee},
            )
            jira_entities[js.issue_key] = (ent, js)
            fkey_alias = rev.raw_payload.get("fixture_key")
            if isinstance(fkey_alias, str) and fkey_alias and fkey_alias not in jira_entities:
                jira_entities[fkey_alias] = (ent, js)
            record_entities[rec.id] = ent
            outcome.entities_by_source["jira"] += 1

            # Explicit assignee person entity (only when supported by Jira field)
            if js.assignee:
                person_ent, created_p = _get_or_create_entity(
                    session,
                    workspace_id=workspace_id,
                    entity_type="person",
                    canonical_key=js.assignee,
                    display_name=js.assignee,
                    project_key=js.project_key,
                    source_type="jira",
                    access_scope_key=rec.access_scope_key,
                    record_id=rec.id,
                    revision_id=rev.id,
                )
                if created_p:
                    outcome.entities_by_source["jira"] += 1
                if _add_link_if_new(
                    session,
                    workspace_id=workspace_id,
                    source_entity=ent,
                    target_entity=person_ent,
                    relationship_type="assigned_to",
                    verification_state="verified",
                    evidence_record_id=rec.id,
                    evidence_revision_id=rev.id,
                    access_scope_key=rec.access_scope_key,
                    evidence_excerpt=f"{js.issue_key} assigned to {js.assignee}",
                ):
                    outcome.verified_links += 1

        elif rec.source_type == "jira":
            subtype = str((rev.raw_payload or {}).get("record_subtype") or "")
            if subtype in {"jira_comment", "jira_attachment", "jira_attachment_extracted"}:
                etype = "comment" if subtype == "jira_comment" else "attachment"
                ent, _ = _get_or_create_entity(
                    session,
                    workspace_id=workspace_id,
                    entity_type=etype,
                    canonical_key=rec.external_id,
                    display_name=rec.title,
                    project_key=rec.project_key,
                    source_type="jira",
                    access_scope_key=rec.access_scope_key,
                    record_id=rec.id,
                    revision_id=rev.id,
                    metadata={
                        "record_subtype": subtype,
                        "issue_key": rev.raw_payload.get("issue_key"),
                        "comment_id": rev.raw_payload.get("comment_id"),
                        "attachment_id": rev.raw_payload.get("attachment_id"),
                    },
                )
                record_entities[rec.id] = ent
                outcome.entities_by_source["jira"] += 1

        elif rec.source_type == "github":
            ent, _ = _get_or_create_entity(
                session,
                workspace_id=workspace_id,
                entity_type="document",
                canonical_key=rec.external_id,
                display_name=rec.title,
                project_key=rec.project_key,
                source_type="github",
                access_scope_key=rec.access_scope_key,
                record_id=rec.id,
                revision_id=rev.id,
                metadata={"repository": rev.raw_payload.get("repository")},
            )
            record_entities[rec.id] = ent
            outcome.entities_by_source["github"] += 1

        elif rec.source_type == "teams":
            ent, _ = _get_or_create_entity(
                session,
                workspace_id=workspace_id,
                entity_type="conversation",
                canonical_key=rec.external_id,
                display_name=rec.title,
                project_key=rec.project_key,
                source_type="teams",
                access_scope_key=rec.access_scope_key,
                record_id=rec.id,
                revision_id=rev.id,
                metadata={"channel_name": rev.raw_payload.get("channel_name")},
            )
            record_entities[rec.id] = ent
            outcome.entities_by_source["teams"] += 1

    # Pass 2: Explicit cross-source & dependency links (never by shared person name!)
    sha_to_issue_keys: dict[str, set[str]] = {}
    for _, rev in rows:
        pl = rev.raw_payload or {}
        sub = str(pl.get("record_subtype") or "")
        if sub in {"github_commit", "github_pr"}:
            keys_found = set(pl.get("issue_keys") or []) | set(
                ISSUE_KEY_RE.findall(rev.normalized_text)
            )
            for sha_field in ("sha", "head_sha", "merge_commit_sha"):
                sval = str(pl.get(sha_field) or "").strip()
                if sval:
                    sha_to_issue_keys.setdefault(sval, set()).update(keys_found)

    for rec, rev in rows:
        src_ent = record_entities.get(rec.id)
        if src_ent is None:
            continue

        if rec.source_type == "jira" and rec.id in jira_states:
            js = jira_states[rec.id]
            for lnk in rev.raw_payload.get("issue_links") or []:
                target_key = str(lnk.get("target_key") or "")
                rel_type = str(lnk.get("type") or "relates_to").replace(" ", "_")
                if target_key in jira_entities:
                    tgt_ent, tgt_js = jira_entities[target_key]
                    if (
                        tgt_js.project_key == js.project_key
                        or rec.workspace_id == tgt_ent.workspace_id
                    ):
                        if _add_link_if_new(
                            session,
                            workspace_id=workspace_id,
                            source_entity=src_ent,
                            target_entity=tgt_ent,
                            relationship_type=rel_type,
                            verification_state="verified",
                            evidence_record_id=rec.id,
                            evidence_revision_id=rev.id,
                            access_scope_key=rec.access_scope_key,
                            evidence_excerpt=f"{js.issue_key} {rel_type} {target_key}",
                        ):
                            outcome.verified_links += 1

        elif rec.source_type == "jira":
            subtype = str((rev.raw_payload or {}).get("record_subtype") or "")
            issue_key = str((rev.raw_payload or {}).get("issue_key") or "")
            if not issue_key:
                m_key = ISSUE_KEY_RE.search(rec.external_id)
                issue_key = m_key.group(1) if m_key else ""
            if subtype in {"jira_comment", "jira_attachment", "jira_attachment_extracted"} and (
                issue_key in jira_entities
            ):
                tgt_ent, _ = jira_entities[issue_key]
                rel = (
                    "has_comment"
                    if subtype == "jira_comment"
                    else (
                        "extracted_attachment"
                        if subtype == "jira_attachment_extracted"
                        else "attached_to"
                    )
                )
                if _add_link_if_new(
                    session,
                    workspace_id=workspace_id,
                    source_entity=src_ent,
                    target_entity=tgt_ent,
                    relationship_type=rel,
                    verification_state="verified",
                    evidence_record_id=rec.id,
                    evidence_revision_id=rev.id,
                    access_scope_key=rec.access_scope_key,
                    evidence_excerpt=rev.normalized_text[:300],
                ):
                    outcome.verified_links += 1

        elif rec.source_type in {"github", "teams"}:
            # Exact issue-key matching within the SAME workspace & compatible project
            pl = rev.raw_payload or {}
            direct_keys = list(ISSUE_KEY_RE.findall(rev.normalized_text))
            sha_val = str(pl.get("sha") or pl.get("head_sha") or "").strip()
            sha_keys = list(sha_to_issue_keys.get(sha_val, ())) if sha_val else []
            mentioned_keys = tuple(dict.fromkeys([*direct_keys, *sha_keys]))
            for key in mentioned_keys:
                if key not in jira_entities:
                    continue
                tgt_ent, tgt_js = jira_entities[key]
                # Require compatible project_key (prevent accidental cross-project/ambiguous link)
                is_project_match = tgt_js.project_key == rec.project_key
                ver_state = "verified" if is_project_match else "unverified_candidate"
                if _add_link_if_new(
                    session,
                    workspace_id=workspace_id,
                    source_entity=src_ent,
                    target_entity=tgt_ent,
                    relationship_type="mentions_issue",
                    verification_state=ver_state,
                    evidence_record_id=rec.id,
                    evidence_revision_id=rev.id,
                    access_scope_key=rec.access_scope_key,
                    evidence_excerpt=rev.normalized_text[:300],
                ):
                    if ver_state == "verified":
                        outcome.verified_links += 1
                        outcome.cross_source_links += 1
                    else:
                        outcome.unverified_candidates += 1

    outcome.elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return outcome
