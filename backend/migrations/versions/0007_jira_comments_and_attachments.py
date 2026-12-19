"""Add Jira client comments and attachments tables with RLS.

Revision ID: 0007_jira_attachments
Revises: 0006_github_activity
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007_jira_attachments"
down_revision = "0006_github_activity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "jira_comments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "record_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("issue_key", sa.String(32), nullable=False),
        sa.Column("comment_id", sa.String(64), nullable=False),
        sa.Column("author_name", sa.String(128), nullable=False),
        sa.Column("author_account_id", sa.String(128), nullable=True),
        sa.Column("author_role", sa.String(32), nullable=False, server_default="commenter"),
        sa.Column("visibility_type", sa.String(32), nullable=True),
        sa.Column("visibility_value", sa.String(128), nullable=True),
        sa.Column("jsd_public", sa.Boolean(), nullable=True),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "issue_key", "comment_id", name="uq_jira_comment_id"),
    )
    op.create_index(
        "ix_jira_comments_ws_issue",
        "jira_comments",
        ["workspace_id", "issue_key", "created_at"],
    )

    op.create_table(
        "jira_attachments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "record_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("issue_key", sa.String(32), nullable=False),
        sa.Column("attachment_id", sa.String(64), nullable=False),
        sa.Column("comment_id", sa.String(64), nullable=True),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(128), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("storage_path", sa.String(512), nullable=True),
        sa.Column("author_name", sa.String(128), nullable=True),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("extraction_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "issue_key", "attachment_id", name="uq_jira_attach_id"),
    )
    op.create_index(
        "ix_jira_attach_ws_issue",
        "jira_attachments",
        ["workspace_id", "issue_key", "extraction_status"],
    )

    for tbl in ("jira_comments", "jira_attachments"):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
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
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tbl} TO sarathi_app;")


def downgrade() -> None:
    for tbl in ("jira_attachments", "jira_comments"):
        op.execute(f"DROP POLICY IF EXISTS sarathi_workspace_isolation ON {tbl};")
        op.drop_table(tbl)
