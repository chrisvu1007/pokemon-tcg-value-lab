"""Reviewed championship provenance and a separate Japan event index."""

import sqlalchemy as sa
from alembic import op

revision = "20261226_0004"
down_revision = "20261226_0003"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "championships",
        sa.Column(
            "tournament_id",
            sa.Integer,
            sa.ForeignKey("tournaments.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("country", sa.String(2), nullable=False),
        sa.Column("tier", sa.String(24), nullable=False),
        sa.Column("division", sa.String(16), nullable=False),
        sa.Column("official", sa.Boolean, nullable=False),
        sa.Column("in_person", sa.Boolean, nullable=False),
        sa.Column("standings_url", sa.Text, nullable=False),
        sa.Column("top_n", sa.Integer, nullable=False),
    )
    op.create_table(
        "japan_tournaments",
        sa.Column("source_url", sa.Text, primary_key=True),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("starts_on", sa.Date, nullable=False),
        sa.Column("format", sa.String(24), nullable=False),
        sa.Column("reported_players", sa.Integer, nullable=False),
    )


def downgrade():
    op.drop_table("japan_tournaments")
    op.drop_table("championships")
