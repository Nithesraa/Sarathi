"""Entity linking and delivery episodes schema with forced RLS.

Revision ID: 0003_entities_and_episodes
Revises: 0002_embedding_table_and_fts
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_entities_and_episodes"
down_revision: str | None = "0002_embedding_table_and_fts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create entities, entity_links, delivery_episodes, episode_evidence with forced RLS."""
    op.create_table(
        "entities",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(32), nullable=False),
        sa.Column("canonical_key", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(512), nullable=False),
        sa.Column("project_key", sa.String(32), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column(
            "record_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_records.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_revisions.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("entity_metadata", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "workspace_id", "entity_type", "canonical_key", name="uq_entity_ws_type_key"
        ),
    )
    op.create_index("ix_entities_ws_project", "entities", ["workspace_id", "project_key"])

    op.create_table(
        "entity_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("relationship_type", sa.String(64), nullable=False),
        sa.Column("verification_state", sa.String(32), nullable=False),
        sa.Column(
            "evidence_record_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "evidence_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("evidence_excerpt", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_entity_id",
            "target_entity_id",
            "relationship_type",
            "evidence_record_id",
            name="uq_entity_link_unique",
        ),
    )
    op.create_index(
        "ix_entity_links_ws_state", "entity_links", ["workspace_id", "verification_state"]
    )

    op.create_table(
        "delivery_episodes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("project_key", sa.String(32), nullable=False),
        sa.Column("issue_key", sa.String(32), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("status", sa.String(64), nullable=False),
        sa.Column("owner", sa.String(128), nullable=False),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary_payload", postgresql.JSONB(), nullable=False),
        sa.Column("verification_state", sa.String(32), nullable=False),
        sa.Column("is_synthetic", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "recomputed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("workspace_id", "issue_key", name="uq_delivery_episode_ws_issue"),
    )
    op.create_index(
        "ix_delivery_episodes_ws_project", "delivery_episodes", ["workspace_id", "project_key"]
    )

    op.create_table(
        "episode_evidence",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "episode_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("delivery_episodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "record_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "episode_id", "record_id", "revision_id", "role", name="uq_episode_evidence_unique"
        ),
    )
    op.create_index("ix_episode_evidence_ep", "episode_evidence", ["episode_id", "source_type"])

    for table in ("entities", "entity_links", "episode_evidence"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY {table}_ws_scope_isolation ON {table}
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

    op.execute("ALTER TABLE delivery_episodes ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE delivery_episodes FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY delivery_episodes_ws_isolation ON delivery_episodes
            USING (workspace_id = NULLIF(current_setting('app.workspace_id', true), ''))
            WITH CHECK (workspace_id = NULLIF(current_setting('app.workspace_id', true), ''));
        """
    )

    for table in ("entities", "entity_links", "delivery_episodes", "episode_evidence"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO sarathi_app;")


def downgrade() -> None:
    """Drop Module 07 tables in reverse dependency order."""
    for table in ("episode_evidence", "delivery_episodes", "entity_links", "entities"):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE;")
