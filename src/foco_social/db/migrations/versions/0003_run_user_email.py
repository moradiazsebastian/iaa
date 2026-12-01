"""Email del autor de cada corrida

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("user_email", sa.String(320), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "user_email")
