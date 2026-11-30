"""Fecha consultable para ordenar sesiones y corridas en el historial."""

from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("monitoring_sessions", sa.Column("created_at", sa.DateTime(timezone=True)))
    sessions = sa.table(
        "monitoring_sessions",
        sa.column("id", sa.String()),
        sa.column("state", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    database = op.get_bind()
    rows = database.execute(sa.select(sessions.c.id, sessions.c.state["created_at"].as_string()))
    for batch in rows.partitions(500):
        database.execute(
            sessions.update()
            .where(sessions.c.id == sa.bindparam("session_id"))
            .values(created_at=sa.bindparam("created_at")),
            [
                {
                    "session_id": session_id,
                    "created_at": datetime.fromisoformat(iso.replace("Z", "+00:00")),
                }
                for session_id, iso in batch
            ],
        )
    with op.batch_alter_table("monitoring_sessions") as batch:
        batch.alter_column("created_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        batch.create_index("ix_monitoring_sessions_created_at", ["created_at"])


def downgrade() -> None:
    with op.batch_alter_table("monitoring_sessions") as batch:
        batch.drop_index("ix_monitoring_sessions_created_at")
        batch.drop_column("created_at")
