"""Deterministic delivery episode synthesis with authorization revalidation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.delivery.linking import extract_and_link_workspace_entities
from app.storage.ids import SARATHI_NAMESPACE
from app.storage.models import (
    DeliveryEpisode,
    DeliveryEvent,
    Entity,
    EntityLink,
    EpisodeEvidence,
    JiraIssueState,
    SourceRecord,
    SourceRevision,
    Workspace,
)

BLOCKER_HINTS = ("blocked", "missing", "unavailable", "cannot run", "cannot execute", "waiting on")
COMMITMENT_HINTS = ("will complete", "i will", "commit")


@dataclass(frozen=True)
class EpisodeView:
    """Authorized delivery episode returned by service and API."""

    episode_id: uuid.UUID
    workspace_id: str
    project_key: str
    issue_key: str
    title: str
    status: str
    owner: str
    due_date: datetime | None
    verification_state: str
    is_synthetic: bool
    as_of: datetime | None
    recomputed_at: datetime
    summary: dict[str, Any]
    evidence: list[dict[str, Any]]


def _det_episode_id(workspace_id: str, issue_key: str) -> uuid.UUID:
    return uuid.uuid5(SARATHI_NAMESPACE, f"episode:{workspace_id}:{issue_key}")


def _det_ev_id(
    episode_id: uuid.UUID, record_id: uuid.UUID, revision_id: uuid.UUID, role: str
) -> uuid.UUID:
    return uuid.uuid5(
        SARATHI_NAMESPACE, f"ep_ev:{episode_id}:{record_id}:{revision_id}:{role}"
    )


def _append_episode_evidence(
    evidence_rows: list[EpisodeEvidence],
    seen_ev_keys: set[tuple[uuid.UUID, uuid.UUID, str]],
    *,
    workspace_id: str,
    episode_id: uuid.UUID,
    record_id: uuid.UUID,
    revision_id: uuid.UUID,
    source_type: str,
    scope_key: str,
    role: str,
    excerpt: str,
    ev_time: datetime | None,
) -> None:
    k = (record_id, revision_id, role)
    if k in seen_ev_keys:
        return
    seen_ev_keys.add(k)
    evidence_rows.append(
        EpisodeEvidence(
            id=_det_ev_id(episode_id, record_id, revision_id, role),
            workspace_id=workspace_id,
            episode_id=episode_id,
            record_id=record_id,
            revision_id=revision_id,
            source_type=source_type,
            access_scope_key=scope_key,
            role=role,
            excerpt=excerpt[:600],
            event_time=ev_time,
        )
    )


def build_workspace_episodes(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
) -> list[DeliveryEpisode]:
    """Recompute entity links and delivery episodes deterministically under RLS."""
    extract_and_link_workspace_entities(
        session, workspace_id=workspace_id, scope_keys=scope_keys
    )

    ws = session.get(Workspace, workspace_id)
    ws_synthetic = bool(ws.is_synthetic) if ws else False

    # Clear existing episodes in this workspace and rebuild from active authorized evidence
    session.execute(
        delete(DeliveryEpisode).where(DeliveryEpisode.workspace_id == workspace_id)
    )
    session.flush()

    jira_rows = session.execute(
        select(JiraIssueState, SourceRecord, SourceRevision)
        .join(SourceRecord, SourceRecord.id == JiraIssueState.record_id)
        .join(SourceRevision, SourceRevision.id == SourceRecord.current_revision_id)
        .where(
            JiraIssueState.workspace_id == workspace_id,
            SourceRecord.access_scope_key.in_(scope_keys),
            SourceRecord.is_deleted.is_(False),
            SourceRevision.is_active.is_(True),
            SourceRevision.is_tombstone.is_(False),
        )
        .order_by(JiraIssueState.issue_key.asc())
    ).all()

    created_episodes: list[DeliveryEpisode] = []
    for js, jira_rec, jira_rev in jira_rows:
        ep_id = _det_episode_id(workspace_id, js.issue_key)

        # Find verified entity links targeting this Jira issue
        issue_ent = session.execute(
            select(Entity).where(
                Entity.workspace_id == workspace_id,
                Entity.entity_type == "issue",
                Entity.canonical_key == js.issue_key,
            )
        ).scalar_one_or_none()

        linked_rows: list[tuple[EntityLink, SourceRecord, SourceRevision]] = []
        if issue_ent is not None:
            linked_rows = list(
                session.execute(
                    select(EntityLink, SourceRecord, SourceRevision)
                    .join(SourceRecord, SourceRecord.id == EntityLink.evidence_record_id)
                    .join(SourceRevision, SourceRevision.id == SourceRecord.current_revision_id)
                    .where(
                        EntityLink.workspace_id == workspace_id,
                        EntityLink.target_entity_id == issue_ent.id,
                        EntityLink.verification_state == "verified",
                        SourceRecord.access_scope_key.in_(scope_keys),
                        SourceRecord.is_deleted.is_(False),
                        SourceRevision.is_active.is_(True),
                        SourceRevision.is_tombstone.is_(False),
                    )
                ).all()
            )

        requirements: list[dict[str, Any]] = []
        commitments: list[dict[str, Any]] = []
        blockers: list[dict[str, Any]] = []
        evidence_rows: list[EpisodeEvidence] = []
        seen_ev_keys: set[tuple[uuid.UUID, uuid.UUID, str]] = set()

        def _add_ev(
            rec_id: uuid.UUID,
            rev_id: uuid.UUID,
            src_type: str,
            scope_key: str,
            role: str,
            excerpt: str,
            ev_time: datetime | None,
            _rows: list[EpisodeEvidence] = evidence_rows,
            _seen: set[tuple[uuid.UUID, uuid.UUID, str]] = seen_ev_keys,
            _ep_id: uuid.UUID = ep_id,
        ) -> None:
            _append_episode_evidence(
                _rows,
                _seen,
                workspace_id=workspace_id,
                episode_id=_ep_id,
                record_id=rec_id,
                revision_id=rev_id,
                source_type=src_type,
                scope_key=scope_key,
                role=role,
                excerpt=excerpt,
                ev_time=ev_time,
            )

        # Jira recorded state evidence
        _add_ev(
            jira_rec.id,
            jira_rev.id,
            "jira",
            jira_rec.access_scope_key,
            "recorded_state",
            f"{js.issue_key} recorded status={js.status}, assignee={js.assignee or 'unknown'}",
            jira_rec.updated_at,
        )

        # Historical events (chronological, separate from current state)
        events = (
            session.execute(
                select(DeliveryEvent)
                .where(
                    DeliveryEvent.workspace_id == workspace_id,
                    DeliveryEvent.record_id == jira_rec.id,
                )
                .order_by(DeliveryEvent.event_time.asc())
            )
            .scalars()
            .all()
        )
        historical_changes: list[dict[str, Any]] = []
        for ev in events:
            historical_changes.append(
                {
                    "event_type": ev.event_type,
                    "actor": ev.actor or "unknown",
                    "summary": ev.summary,
                    "event_time": ev.event_time.isoformat(),
                }
            )
            if any(h in ev.summary.lower() for h in BLOCKER_HINTS):
                blockers.append(
                    {"source": "jira", "text": ev.summary, "record_id": str(jira_rec.id)}
                )
            _add_ev(
                jira_rec.id,
                jira_rev.id,
                "jira",
                jira_rec.access_scope_key,
                "historical_event",
                f"[{ev.event_time.isoformat()}] {ev.actor}: {ev.summary}",
                ev.event_time,
            )

        # Cross-source GitHub, Jira sub-records & Teams linked evidence
        commits: list[dict[str, Any]] = []
        pull_requests: list[dict[str, Any]] = []
        workflows: list[dict[str, Any]] = []
        deployments: list[dict[str, Any]] = []
        client_feedback: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []

        for _, lrec, lrev in linked_rows:
            lpayload = lrev.raw_payload or {}
            lsub = str(lpayload.get("record_subtype") or "")
            if lrec.source_type == "github":
                if lsub == "github_commit":
                    commits.append(
                        {
                            "sha": lpayload.get("sha"),
                            "message": lpayload.get("message"),
                            "author": lpayload.get("author"),
                            "source_url": lrec.origin_url,
                        }
                    )
                    _add_ev(
                        lrec.id, lrev.id, "github", lrec.access_scope_key,
                        "commit", lrev.normalized_text[:300], lrev.event_time,
                    )
                elif lsub == "github_pr":
                    pull_requests.append(
                        {
                            "pr_number": lpayload.get("pr_number"),
                            "title": lpayload.get("title"),
                            "state": lpayload.get("state"),
                            "merged": lpayload.get("merged"),
                            "source_url": lrec.origin_url,
                        }
                    )
                    _add_ev(
                        lrec.id, lrev.id, "github", lrec.access_scope_key,
                        "pull_request", lrev.normalized_text[:300], lrev.event_time,
                    )
                elif lsub in {"github_workflow", "github_check"}:
                    workflows.append(
                        {
                            "name": lpayload.get("workflow_name") or lpayload.get("name"),
                            "conclusion": lpayload.get("conclusion"),
                            "head_sha": lpayload.get("head_sha"),
                            "source_url": lrec.origin_url,
                        }
                    )
                    _add_ev(
                        lrec.id, lrev.id, "github", lrec.access_scope_key,
                        "workflow", lrev.normalized_text[:300], lrev.event_time,
                    )
                elif lsub == "github_deployment":
                    statuses = lpayload.get("statuses") or []
                    dep_status = lpayload.get("current_status") or (
                        str(statuses[-1].get("state") or "Unverified") if statuses else "Unverified"
                    )
                    deployments.append(
                        {
                            "environment": lpayload.get("environment"),
                            "sha": lpayload.get("sha"),
                            "current_status": dep_status,
                            "source_url": lrec.origin_url,
                        }
                    )
                    _add_ev(
                        lrec.id, lrev.id, "github", lrec.access_scope_key,
                        "deployment", lrev.normalized_text[:300], lrev.event_time,
                    )
                else:
                    requirements.append(
                        {
                            "title": lrec.title,
                            "external_id": lrec.external_id,
                            "record_id": str(lrec.id),
                            "excerpt": lrev.normalized_text[:280],
                        }
                    )
                    _add_ev(
                        lrec.id,
                        lrev.id,
                        "github",
                        lrec.access_scope_key,
                        "requirement",
                        lrev.normalized_text[:400],
                        lrev.event_time,
                    )
            elif lrec.source_type == "jira" and lsub == "jira_comment":
                client_feedback.append(
                    {
                        "comment_id": lpayload.get("comment_id"),
                        "author_name": lpayload.get("author_name"),
                        "author_role": lpayload.get("author_role"),
                        "body_text": lpayload.get("body_text") or lrev.normalized_text[:240],
                        "source_url": lrec.origin_url,
                    }
                )
                _add_ev(
                    lrec.id, lrev.id, "jira", lrec.access_scope_key,
                    "client_feedback", lrev.normalized_text[:300], lrev.event_time,
                )
            elif lrec.source_type == "jira" and lsub == "jira_attachment_extracted":
                attachments.append(
                    {
                        "attachment_id": lpayload.get("attachment_id"),
                        "filename": lpayload.get("filename"),
                        "extraction_method": lpayload.get("extraction_method"),
                        "page_count": lpayload.get("page_count"),
                        "source_url": lrec.origin_url,
                    }
                )
                _add_ev(
                    lrec.id, lrev.id, "jira", lrec.access_scope_key,
                    "attachment", lrev.normalized_text[:300], lrev.event_time,
                )
            elif lrec.source_type == "teams":
                for msg in lrev.raw_payload.get("normalized_messages") or []:
                    if msg.get("is_deleted"):
                        continue
                    txt = str(msg.get("text") or "")
                    low = txt.lower()
                    if js.issue_key.lower() in low or any(
                        h in low for h in (*BLOCKER_HINTS, *COMMITMENT_HINTS)
                    ):
                        if any(h in low for h in COMMITMENT_HINTS):
                            commitments.append(
                                {
                                    "author": msg.get("author", "unknown"),
                                    "message_id": msg.get("message_id"),
                                    "text": txt,
                                    "record_id": str(lrec.id),
                                }
                            )
                            _add_ev(
                                lrec.id,
                                lrev.id,
                                "teams",
                                lrec.access_scope_key,
                                "commitment",
                                f"{msg.get('author')} ({msg.get('message_id')}): {txt}",
                                lrev.event_time,
                            )
                        if any(h in low for h in BLOCKER_HINTS):
                            blockers.append(
                                {
                                    "source": "teams",
                                    "author": msg.get("author", "unknown"),
                                    "message_id": msg.get("message_id"),
                                    "text": txt,
                                    "record_id": str(lrec.id),
                                }
                            )
                            _add_ev(
                                lrec.id,
                                lrev.id,
                                "teams",
                                lrec.access_scope_key,
                                "blocker",
                                f"{msg.get('author')} ({msg.get('message_id')}): {txt}",
                                lrev.event_time,
                            )

        dependencies = [
            {"type": lnk.get("type", "relates to"), "target_key": lnk.get("target_key", "unknown")}
            for lnk in (jira_rev.raw_payload.get("issue_links") or [])
        ]

        conflicts: list[str] = []
        inferred_risks: list[str] = []
        proposed_actions: list[str] = []
        if blockers and js.status in {"In Progress", "In Review"}:
            conflicts.append(
                f"Jira records {js.issue_key} as '{js.status}', while reported evidence "
                f"indicates an active blocker ({len(blockers)} report(s))."
            )
            inferred_risks.append(
                f"Delivery of {js.issue_key} is at risk because required verification/testing "
                f"is blocked; this is a risk inference, not a confirmed release failure."
            )
            proposed_actions.append(
                f"Ask {js.assignee or 'the issue owner'} and QA to confirm blocker resolution ETA "
                "before release promotion."
            )

        limitations: list[str] = []
        if not requirements:
            limitations.append("No verified GitHub requirement document linked to this issue.")
        if not commitments:
            limitations.append("No explicit Teams delivery commitment found for this issue.")

        prod_statuses = [
            d["current_status"] for d in deployments if d.get("environment") == "production"
        ]
        stg_statuses = [
            d["current_status"] for d in deployments if d.get("environment") == "staging"
        ]
        prod_state = prod_statuses[-1] if prod_statuses else "Unverified"
        stg_state = stg_statuses[-1] if stg_statuses else "Unverified"
        if js.status == "Done" and prod_state != "success":
            conflicts.append(
                f"Jira marks {js.issue_key} as Done, but production deployment status is "
                f"'{prod_state}'."
            )

        summary_payload = {
            "recorded_state": {
                "status": js.status,
                "priority": js.priority or "unknown",
                "assignee": js.assignee or "unknown",
                "due_date": js.due_date.isoformat() if js.due_date else "unknown",
                "staging_deployment": stg_state,
                "production_deployment": prod_state,
            },
            "intended_requirements": requirements,
            "explicit_commitments": commitments,
            "reported_blockers": blockers,
            "commits": commits,
            "pull_requests": pull_requests,
            "workflows": workflows,
            "deployments": deployments,
            "client_feedback": client_feedback,
            "attachments": attachments,
            "dependencies": dependencies,
            "historical_changes": historical_changes,
            "conflicts": conflicts,
            "inferred_risks": inferred_risks,
            "proposed_actions": proposed_actions,
            "limitations": limitations,
        }

        ep = DeliveryEpisode(
            id=ep_id,
            workspace_id=workspace_id,
            project_key=js.project_key,
            issue_key=js.issue_key,
            title=js.summary,
            status=js.status,
            owner=js.assignee or "unknown",
            due_date=js.due_date,
            summary_payload=summary_payload,
            verification_state="verified" if evidence_rows else "unknown",
            is_synthetic=bool(ws_synthetic and jira_rev.raw_payload.get("is_synthetic", False)),
            as_of=jira_rev.event_time,
            recomputed_at=datetime.now(UTC),
        )
        session.add(ep)
        session.flush()
        for ev_row in evidence_rows:
            session.add(ev_row)
        session.flush()
        created_episodes.append(ep)

    return created_episodes


def list_authorized_episodes(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    issue_key: str | None = None,
    project_key: str | None = None,
    source_type: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[EpisodeView]:
    """Read episodes while revalidating authorization for every supporting evidence record."""
    filters: list[Any] = [DeliveryEpisode.workspace_id == workspace_id]
    if issue_key:
        filters.append(DeliveryEpisode.issue_key == issue_key)
    if project_key:
        filters.append(DeliveryEpisode.project_key == project_key)

    episodes = (
        session.execute(
            select(DeliveryEpisode)
            .where(*filters)
            .order_by(DeliveryEpisode.issue_key.asc())
        )
        .scalars()
        .all()
    )

    views: list[EpisodeView] = []
    for ep in episodes:
        ev_filters: list[Any] = [
            EpisodeEvidence.episode_id == ep.id,
            EpisodeEvidence.workspace_id == workspace_id,
            EpisodeEvidence.access_scope_key.in_(scope_keys),
            SourceRecord.access_scope_key.in_(scope_keys),
            SourceRecord.is_deleted.is_(False),
            SourceRevision.is_active.is_(True),
            SourceRevision.is_tombstone.is_(False),
        ]
        if source_type:
            ev_filters.append(EpisodeEvidence.source_type == source_type)
        if date_from is not None:
            ev_filters.append(EpisodeEvidence.event_time >= date_from)
        if date_to is not None:
            ev_filters.append(EpisodeEvidence.event_time <= date_to)

        ev_rows = (
            session.execute(
                select(EpisodeEvidence)
                .join(SourceRecord, SourceRecord.id == EpisodeEvidence.record_id)
                .join(SourceRevision, SourceRevision.id == EpisodeEvidence.revision_id)
                .where(*ev_filters)
                .order_by(EpisodeEvidence.source_type.asc(), EpisodeEvidence.role.asc())
            )
            .scalars()
            .all()
        )
        # Do not leak an episode if none of its backing evidence is currently authorized
        if not ev_rows:
            continue

        authorized_rec_ids = {str(ev.record_id) for ev in ev_rows}
        summary = dict(ep.summary_payload)
        # Filter summary lists to currently authorized record IDs only (never leak hidden records)
        for key in ("intended_requirements", "explicit_commitments", "reported_blockers"):
            summary[key] = [
                item for item in (summary.get(key) or [])
                if item.get("record_id") in authorized_rec_ids
            ]
        if not summary["reported_blockers"] and not summary.get("deployments"):
            summary["conflicts"] = []
            summary["inferred_risks"] = []

        views.append(
            EpisodeView(
                episode_id=ep.id,
                workspace_id=ep.workspace_id,
                project_key=ep.project_key,
                issue_key=ep.issue_key,
                title=ep.title,
                status=ep.status,
                owner=ep.owner,
                due_date=ep.due_date,
                verification_state=ep.verification_state,
                is_synthetic=ep.is_synthetic,
                as_of=ep.as_of,
                recomputed_at=ep.recomputed_at,
                summary=summary,
                evidence=[
                    {
                        "record_id": str(ev.record_id),
                        "revision_id": str(ev.revision_id),
                        "source_type": ev.source_type,
                        "role": ev.role,
                        "excerpt": ev.excerpt,
                        "event_time": ev.event_time.isoformat() if ev.event_time else None,
                    }
                    for ev in ev_rows
                ],
            )
        )
    return views
