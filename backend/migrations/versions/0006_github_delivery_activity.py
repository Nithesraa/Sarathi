"""Add GitHub commits, pull requests, workflow runs, check runs, and deployments.

Revision ID: 0006_github_activity
Revises: 0005_durable_jobs
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006_github_activity"
down_revision = "0005_durable_jobs"
branch_labels = None
depends_on = None

_TABLES = (
    "github_commits",
    "github_pull_requests",
    "github_workflow_runs",
    "github_check_runs",
    "github_deployments",
)


def upgrade() -> None:
    op.create_table(
        "github_commits",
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
        sa.Column("repository", sa.String(255), nullable=False),
        sa.Column("branch", sa.String(128), nullable=False),
        sa.Column("sha", sa.String(64), nullable=False),
        sa.Column("author", sa.String(128), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "changed_files",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "issue_keys", postgresql.ARRAY(sa.String(32)), nullable=False, server_default="{}"
        ),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "repository", "sha", name="uq_gh_commit_sha"),
    )
    op.create_index(
        "ix_gh_commits_ws_repo", "github_commits", ["workspace_id", "repository", "committed_at"]
    )

    op.create_table(
        "github_pull_requests",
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
        sa.Column("repository", sa.String(255), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("merged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("review_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("head_sha", sa.String(64), nullable=False),
        sa.Column("merge_commit_sha", sa.String(64), nullable=True),
        sa.Column("base_branch", sa.String(128), nullable=False),
        sa.Column("author", sa.String(128), nullable=False),
        sa.Column(
            "changed_files",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "issue_keys", postgresql.ARRAY(sa.String(32)), nullable=False, server_default="{}"
        ),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "repository", "pr_number", name="uq_gh_pr_num"),
    )
    op.create_index(
        "ix_gh_prs_ws_repo", "github_pull_requests", ["workspace_id", "repository", "updated_at"]
    )

    op.create_table(
        "github_workflow_runs",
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
        sa.Column("repository", sa.String(255), nullable=False),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("workflow_name", sa.String(255), nullable=False),
        sa.Column("head_branch", sa.String(128), nullable=False),
        sa.Column("head_sha", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("conclusion", sa.String(32), nullable=False),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "repository", "run_id", name="uq_gh_wf_run"),
    )
    op.create_index(
        "ix_gh_wf_ws_sha", "github_workflow_runs", ["workspace_id", "repository", "head_sha"]
    )

    op.create_table(
        "github_check_runs",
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
        sa.Column("repository", sa.String(255), nullable=False),
        sa.Column("check_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("head_sha", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("conclusion", sa.String(32), nullable=False),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("workspace_id", "repository", "check_id", name="uq_gh_check_run"),
    )
    op.create_index(
        "ix_gh_checks_ws_sha", "github_check_runs", ["workspace_id", "repository", "head_sha"]
    )

    op.create_table(
        "github_deployments",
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
        sa.Column("repository", sa.String(255), nullable=False),
        sa.Column("deployment_id", sa.String(64), nullable=False),
        sa.Column("environment", sa.String(64), nullable=False),
        sa.Column("sha", sa.String(64), nullable=False),
        sa.Column("current_status", sa.String(32), nullable=False, server_default="Unverified"),
        sa.Column(
            "status_history",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("creator", sa.String(128), nullable=False),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "repository", "deployment_id", name="uq_gh_deploy_id"),
    )
    op.create_index(
        "ix_gh_deploy_ws_env",
        "github_deployments",
        ["workspace_id", "repository", "environment", "sha"],
    )

    for tbl in _TABLES:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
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
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tbl} TO sarathi_app;")


def downgrade() -> None:
    for tbl in reversed(_TABLES):
        op.execute(f"DROP POLICY IF EXISTS sarathi_workspace_isolation ON {tbl};")
        op.drop_table(tbl)
