"""Transaction-local PostgreSQL Row-Level Security (RLS) context helper."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session


def set_rls_context(
    session: Session,
    workspace_id: str,
    scope_keys: Iterable[str],
) -> None:
    """Bind workspace and scope keys to the current transaction only (SET LOCAL).

    Using set_config(..., is_local=true) guarantees connection-pool reuse never
    leaks authorization settings from one request/transaction to the next.
    """
    cleaned_scopes = ",".join(s.strip() for s in scope_keys if s.strip())
    session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws_id, true), "
            "set_config('app.scope_keys', :scopes, true)"
        ),
        {"ws_id": workspace_id, "scopes": cleaned_scopes},
    )


def clear_rls_context(session: Session) -> None:
    """Explicitly clear transaction-local RLS settings (fail-closed)."""
    session.execute(
        text(
            "SELECT set_config('app.workspace_id', '', true), "
            "set_config('app.scope_keys', '', true)"
        )
    )
