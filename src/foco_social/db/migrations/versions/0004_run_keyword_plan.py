"""Plan de keywords de cada corrida: origen, primera lista, descartadas, agregadas y resultados

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

JsonType = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    # La tabla runs ya tiene Row Level Security (migración 0001): la columna nueva queda cubierta
    op.add_column("runs", sa.Column("keyword_plan", JsonType, nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "keyword_plan")
