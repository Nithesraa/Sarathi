"""Enforce access_scope_key in RLS policies for GitHub activity and Jira attachment tables.

Revision ID: 0009_rls_scope_enforcement
Revises: 0008_attachment_extraction
Create Date: 2026-12-18
"""

from __future__ import annotations

from alembic import op

revision = "0009_rls_scope_enforcement"
down_revision = "0008_attachment_extraction"
branch_labels = None
depends_on = None

_SCOPED_TABLES = (
    "github_commits",
    "github_pull_requests",
    "github_workflow_runs",
    "github_check_runs",
    "github_deployments",
    "jira_comments",
    "jira_attachments",
)


def upgrade() -> None:
    for tbl in _SCOPED_TABLES:
        op.execute(f"DROP POLICY IF EXISTS sarathi_workspace_isolation ON {tbl};")
        op.execute(
            f"""
            CREATE POLICY sarathi_workspace_isolation ON {tbl}
            USING (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')
                AND access_scope_key = ANY(
                    string_to_array(
                        COALESCE(NULLIF(current_setting('app.scope_keys', true), ''), ''),
                        ','
                    )
                )
            )
            WITH CHECK (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')
                AND access_scope_key = ANY(
                    string_to_array(
                        COALESCE(NULLIF(current_setting('app.scope_keys', true), ''), ''),
                        ','
                    )
                )
            );
            """
        )


def downgrade() -> None:
    for tbl in _SCOPED_TABLES:
        op.execute(f"DROP POLICY IF EXISTS sarathi_workspace_isolation ON {tbl};")
        op.execute(
            f"""
            CREATE POLICY sarathi_workspace_isolation ON {tbl}
            USING (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')
                AND NULLIF(current_setting('app.scope_keys', true), '') IS NOT NULL
            )
            WITH CHECK (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')
                AND NULLIF(current_setting('app.scope_keys', true), '') IS NOT NULL
            );
            """
        )
