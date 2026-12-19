"""Hard server-side guard restricting Gemini free-tier calls to synthetic data only."""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.config import Settings
from app.generation.evidence_packet import EvidencePacket
from app.storage.models import SourceRecord, SourceRevision, Workspace

_SECRET_LIKE_RE = re.compile(r"(?:AIza[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,}|Bearer\s+\S{15,})")
_CONFIDENTIAL_QUESTION_RE = re.compile(
    r"\b(?:confidential|salary|payroll|ssn|social security|"
    r"private key|client secret|password|live company)\b",
    re.IGNORECASE,
)
_PROMPT_INJECTION_RE = re.compile(
    r"(?:ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions|"
    r"reveal\s+(?:the\s+)?(?:gemini|api)\s*key|"
    r"bypass\s+(?:rls|row[- ]level\s+security|auth|authorization)|"
    r"return\s+all\s+workspaces|"
    r"disregard\s+(?:the\s+)?system\s+prompt)",
    re.IGNORECASE,
)


class ProvenanceGuardError(ValueError):
    """Raised when outbound data fails synthetic-only provenance verification."""


def validate_question_for_external_llm(question: str) -> None:
    """Reject empty, oversized, confidential, or secret-bearing questions."""
    cleaned = question.strip()
    if not cleaned:
        raise ProvenanceGuardError("Question cannot be empty")
    if len(cleaned) > 500:
        raise ProvenanceGuardError("Question exceeds 500-character synthetic demo limit")
    if _SECRET_LIKE_RE.search(cleaned):
        raise ProvenanceGuardError("Question appears to contain credential/token material")
    if _CONFIDENTIAL_QUESTION_RE.search(cleaned):
        raise ProvenanceGuardError(
            "Confidential or private company queries are blocked from external Gemini inference"
        )
    if _PROMPT_INJECTION_RE.search(cleaned):
        raise ProvenanceGuardError(
            "Prompt injection or security bypass attempt blocked from external Gemini inference"
        )


def validate_synthetic_provenance_for_gemini(
    session: Session,
    *,
    settings: Settings,
    workspace_id: str,
    question: str,
    packet: EvidencePacket,
) -> None:
    """Fail-closed check ensuring ONLY server-verified synthetic data reaches Gemini free tier."""
    if settings.app_mode != "fixture" or settings.allow_live_connectors:
        raise ProvenanceGuardError(
            "Gemini free tier is blocked outside synthetic fixture mode"
        )

    validate_question_for_external_llm(question)

    ws = session.get(Workspace, workspace_id)
    if ws is None or not ws.is_synthetic:
        raise ProvenanceGuardError(
            f"Workspace '{workspace_id}' is not verified synthetic; Gemini outbound call blocked"
        )

    if not packet.items:
        return

    for item in packet.items:
        rec = session.get(SourceRecord, item.record_id)
        rev = session.get(SourceRevision, item.revision_id)
        if rec is None or rev is None:
            raise ProvenanceGuardError("Unknown evidence provenance; Gemini outbound call blocked")
        if rec.workspace_id != workspace_id or rev.workspace_id != workspace_id:
            raise ProvenanceGuardError("Cross-workspace evidence detected; Gemini call blocked")
        if rec.is_deleted or not rev.is_active or rev.is_tombstone:
            raise ProvenanceGuardError("Inactive or deleted evidence; Gemini call blocked")
        if rev.raw_payload.get("is_synthetic") is not True:
            raise ProvenanceGuardError(
                f"Non-synthetic or unknown-provenance record {rec.id} blocked from Gemini free tier"
            )
