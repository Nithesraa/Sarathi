"""Model-versioned pgvector embedding table and identifier FTS column.

Revision ID: 0002_embedding_table_and_fts
Revises: 0001_canonical_schema_and_rls
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0002_embedding_table_and_fts"
down_revision: str | None = "0001_canonical_schema_and_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EMBEDDING_TABLE = "chunk_embeddings_bge_small_en_v15_384"


def upgrade() -> None:
    """Create model-versioned embedding table with forced RLS and simple FTS index."""
    op.create_table(
        EMBEDDING_TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "chunk_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("chunks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("source_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("access_scope_key", sa.String(64), nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column("model_id", sa.String(128), nullable=False),
        sa.Column("model_revision", sa.String(64), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("chunking_version", sa.String(16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "chunk_id",
            "model_id",
            "model_revision",
            name="uq_chunk_emb_chunk_model_rev",
        ),
        sa.CheckConstraint("dimension = 384", name="ck_emb_dim_384"),
    )
    op.create_index(
        "ix_emb_ws_scope",
        EMBEDDING_TABLE,
        ["workspace_id", "access_scope_key"],
    )
    op.create_index(
        "ix_emb_model_rev",
        EMBEDDING_TABLE,
        ["model_id", "model_revision"],
    )

    op.execute(f"ALTER TABLE {EMBEDDING_TABLE} ENABLE ROW LEVEL SECURITY;")
    op.execute(f"ALTER TABLE {EMBEDDING_TABLE} FORCE ROW LEVEL SECURITY;")
    op.execute(
        f"""
        CREATE POLICY {EMBEDDING_TABLE}_ws_scope_isolation ON {EMBEDDING_TABLE}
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
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {EMBEDDING_TABLE} TO sarathi_app;"
    )

    # Add identifier-oriented simple tsvector column + GIN index on chunks
    op.add_column(
        "chunks",
        sa.Column("search_vector_simple", postgresql.TSVECTOR(), nullable=True),
    )
    op.create_index(
        "ix_chunks_search_vector_simple",
        "chunks",
        ["search_vector_simple"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    """Drop identifier FTS column and embedding table."""
    op.drop_index("ix_chunks_search_vector_simple", table_name="chunks")
    op.drop_column("chunks", "search_vector_simple")
    op.drop_table(EMBEDDING_TABLE)
