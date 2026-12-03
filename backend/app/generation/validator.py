"""Structured JSON validation, citation membership checks, and freshness rechecks."""

from __future__ import annotations

import uuid

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.generation.evidence_packet import EvidencePacket
from app.generation.schemas import CitationOut, LlmGeneratedAnswer
from app.storage.models import AccessScope, SourceRecord, SourceRevision


class AnswerValidationError(ValueError):
    """Raised when LLM output fails schema or citation integrity checks."""


def validate_and_build_citations(
    raw_json_text: str,
    packet: EvidencePacket,
    workspace_id: str,
) -> tuple[LlmGeneratedAnswer, list[CitationOut]]:
    """Validate LLM JSON schema, citation membership, and construct server-side citations."""
    try:
        parsed = LlmGeneratedAnswer.model_validate_json(raw_json_text)
    except ValidationError as exc:
        raise AnswerValidationError(f"Invalid answer JSON schema: {exc}") from exc

    referenced_ids: list[str] = []
    seen_ids: set[str] = set()

    for claim in parsed.claims:
        for eid in claim.evidence_ids:
            if eid not in packet.id_map:
                raise AnswerValidationError(f"Hallucinated or unauthorized evidence ID: {eid}")
            if eid not in seen_ids:
                seen_ids.add(eid)
                referenced_ids.append(eid)

        if parsed.status == "answered" and claim.kind in {"fact", "reported", "inference"}:
            if not claim.evidence_ids:
                raise AnswerValidationError(
                    f"Claim of kind '{claim.kind}' is missing required evidence_ids"
                )

    if parsed.status == "answered" and not parsed.claims:
        raise AnswerValidationError("Status 'answered' requires at least one claim")

    citations: list[CitationOut] = []
    for eid in referenced_ids:
        item = packet.id_map[eid]
        citations.append(
            CitationOut(
                id=eid,
                source_type=item.source_type,
                record_id=str(item.record_id),
                revision_id=str(item.revision_id),
                chunk_id=str(item.chunk_id) if item.chunk_id else None,
                evidence_ref=f"/api/v1/evidence/{item.record_id}?workspace_id={workspace_id}",
                url=item.origin_url,
                title=item.title,
                excerpt=item.excerpt[:300],
                source_locator=item.source_locator,
            )
        )

    return parsed, citations


def recheck_packet_freshness_and_auth(
    session: Session,
    *,
    principal_id: uuid.UUID,
    workspace_id: str,
    packet: EvidencePacket,
) -> tuple[bool, tuple[str, ...]]:
    """Re-verify principal scopes and active revisions for all packet items before return/poll."""
    active_scopes = (
        session.execute(
            select(AccessScope.scope_key).where(
                AccessScope.principal_id == principal_id,
                AccessScope.workspace_id == workspace_id,
                AccessScope.revoked_at.is_(None),
            )
        )
        .scalars()
        .all()
    )
    if not active_scopes:
        return False, ()
    scope_tuple = tuple(sorted(set(active_scopes)))

    for item in packet.items:
        rec = session.execute(
            select(SourceRecord).where(
                SourceRecord.id == item.record_id,
                SourceRecord.workspace_id == workspace_id,
                SourceRecord.access_scope_key.in_(scope_tuple),
                SourceRecord.is_deleted.is_(False),
            )
        ).scalar_one_or_none()
        if rec is None or rec.current_revision_id != item.revision_id:
            return False, scope_tuple

        rev = session.execute(
            select(SourceRevision).where(
                SourceRevision.id == item.revision_id,
                SourceRevision.is_active.is_(True),
                SourceRevision.is_tombstone.is_(False),
            )
        ).scalar_one_or_none()
        if rev is None:
            return False, scope_tuple

    return True, scope_tuple
