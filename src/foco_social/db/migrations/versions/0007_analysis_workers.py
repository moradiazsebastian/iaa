"""Presencia y capacidades de los workers de análisis."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "analysis_workers",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("methods", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE analysis_workers ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("analysis_workers")
