"""Add extraction metadata columns to jira_attachments.

Revision ID: 0008_attachment_extraction
Revises: 0007_jira_attachments
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_attachment_extraction"
down_revision = "0007_jira_attachments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jira_attachments",
        sa.Column("extraction_method", sa.String(64), nullable=True),
    )
    op.add_column(
        "jira_attachments",
        sa.Column("page_count", sa.Integer(), nullable=True),
    )
    op.add_column(
        "jira_attachments",
        sa.Column("extraction_error", sa.String(512), nullable=True),
    )
    op.add_column(
        "jira_attachments",
        sa.Column(
            "extracted_record_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_records.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("jira_attachments", "extracted_record_id")
    op.drop_column("jira_attachments", "extraction_error")
    op.drop_column("jira_attachments", "page_count")
    op.drop_column("jira_attachments", "extraction_method")
