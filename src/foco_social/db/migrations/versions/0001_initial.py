"""Tablas iniciales: runs, topics, assignments y spans

Revision ID: 0001
Revises:
Create Date: 2026-11-28
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

JsonType = sa.JSON().with_variant(JSONB(), "postgresql")
TABLES = ["runs", "topics", "assignments", "spans"]


def upgrade() -> None:
    op.create_table(
        "runs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("theme", sa.String(200), nullable=False),
        sa.Column("method", sa.String(32), nullable=False),
        sa.Column("llm_model", sa.String(100), nullable=True),
        sa.Column("params", JsonType, nullable=False),
        sa.Column("keywords", JsonType, nullable=False),
        sa.Column("stats", JsonType, nullable=False),
        sa.Column("metrics", JsonType, nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_runs_user_id", "runs", ["user_id"])
    op.create_index("ix_runs_status", "runs", ["status"])
    op.create_index("ix_runs_created_at", "runs", ["created_at"])

    op.create_table(
        "topics",
        sa.Column(
            "run_id", sa.String(64), sa.ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("path", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("n_tweets", sa.Integer(), nullable=False),
        sa.Column("share_of_parent", sa.Float(), nullable=False),
        sa.Column("share_of_total", sa.Float(), nullable=False),
        sa.Column("sample_tweet_ids", JsonType, nullable=False),
    )

    op.create_table(
        "assignments",
        sa.Column(
            "run_id", sa.String(64), sa.ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("tweet_id", sa.String(64), primary_key=True),
        sa.Column("topic_path", sa.String(32), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
    )

    op.create_table(
        "spans",
        sa.Column(
            "run_id", sa.String(64), sa.ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("parent_id", sa.String(32), nullable=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("input", JsonType, nullable=False),
        sa.Column("output", JsonType, nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=False),
        sa.Column("tokens_out", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("cache_hit", sa.Boolean(), nullable=False),
        sa.Column("attributes", JsonType, nullable=False),
    )

    if op.get_bind().dialect.name == "postgresql":
        # Supabase publica las tablas de `public` en su API REST, cuya clave anónima llega al
        # navegador. RLS sin políticas bloquea ese acceso; el backend se conecta con el rol
        # dueño de la base y no se ve afectado.
        for table in TABLES:
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
