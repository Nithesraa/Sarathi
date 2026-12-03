"""Deterministic UUIDv5 identifiers and SHA-256 content hashing."""

from __future__ import annotations

import hashlib
import uuid

SARATHI_NAMESPACE = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")


def sha256_text(value: str) -> str:
    """Return lowercase hex SHA-256 digest of a UTF-8 string."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def deterministic_record_id(
    workspace_id: str,
    source_type: str,
    external_id: str,
) -> uuid.UUID:
    """Generate a stable UUIDv5 for a canonical source record."""
    key = f"record:{workspace_id}:{source_type}:{external_id}"
    return uuid.uuid5(SARATHI_NAMESPACE, key)


def deterministic_revision_id(record_id: uuid.UUID, version_hash: str) -> uuid.UUID:
    """Generate a stable UUIDv5 for an immutable source revision."""
    key = f"revision:{record_id}:{version_hash}"
    return uuid.uuid5(SARATHI_NAMESPACE, key)


def deterministic_chunk_id(
    workspace_id: str,
    source_type: str,
    record_id: uuid.UUID,
    revision_id: uuid.UUID,
    chunk_index: int,
    span_key: str,
) -> uuid.UUID:
    """Generate a stable UUIDv5 for a chunk within a specific revision and span."""
    key = f"chunk:{workspace_id}:{source_type}:{record_id}:{revision_id}:{chunk_index}:{span_key}"
    return uuid.uuid5(SARATHI_NAMESPACE, key)


def deterministic_principal_id(username: str) -> uuid.UUID:
    """Generate a stable UUIDv5 for a demo principal."""
    return uuid.uuid5(SARATHI_NAMESPACE, f"principal:{username}")
