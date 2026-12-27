"""Track bounded discovery and price attempts without modifying existing rows."""

import sqlalchemy as sa
from alembic import op

revision = "20261225_0002"
down_revision = "20261129_0001"
branch_labels = None
depends_on = None


def upgrade():
    stamp = sa.DateTime(timezone=True)
    op.create_table(
        "event_windows",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("format", sa.String(12), nullable=False, index=True),
        sa.Column("start_at", stamp, nullable=False),
        sa.Column("cutoff", stamp, nullable=False),
        sa.Column("min_players", sa.Integer, nullable=False),
        sa.Column("next_page", sa.Integer, nullable=False),
        sa.Column("anchor", sa.JSON, nullable=False),
        sa.Column("exhausted", sa.Boolean, nullable=False),
        sa.Column("completed_at", stamp),
        sa.Column("completed_run_id", sa.Integer, sa.ForeignKey("ingest_runs.id")),
    )
    op.create_table(
        "event_work",
        sa.Column("window_id", sa.Integer, sa.ForeignKey("event_windows.id"), primary_key=True),
        sa.Column("source_id", sa.String(100), primary_key=True),
        sa.Column("starts_at", stamp, nullable=False),
        sa.Column("players", sa.Integer, nullable=False),
        sa.Column("done", sa.Boolean, nullable=False),
    )
    op.create_table(
        "price_attempts",
        sa.Column("provider", sa.String(18), primary_key=True),
        sa.Column("printing_id", sa.Integer, sa.ForeignKey("card_printings.id"), primary_key=True),
        sa.Column("attempted_at", stamp, nullable=False),
        sa.Column("retry_at", stamp),
        sa.Column("outcome", sa.String(12), nullable=False),
        sa.Column("misses", sa.Integer, nullable=False),
    )


def downgrade():
    op.drop_table("price_attempts")
    op.drop_table("event_work")
    op.drop_table("event_windows")
