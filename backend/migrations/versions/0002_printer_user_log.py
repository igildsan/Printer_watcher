"""Add printer user state and event history."""

import sqlalchemy as sa
from alembic import op

revision = "0002_printer_user_log"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "printer_user_states",
        sa.Column("printer_id", sa.String(36), primary_key=True),
        sa.Column("username", sa.String(255)),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["printer_id"], ["printers.id"], ondelete="CASCADE"),
        if_not_exists=True,
    )
    op.create_table(
        "printer_user_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("printer_id", sa.String(36), nullable=False),
        sa.Column("username", sa.String(255), nullable=False),
        sa.Column("event", sa.String(12), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["printer_id"], ["printers.id"], ondelete="CASCADE"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_printer_user_events_printer_time",
        "printer_user_events",
        ["printer_id", "observed_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_printer_user_events_observed_at",
        "printer_user_events",
        ["observed_at"],
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_table("printer_user_events")
    op.drop_table("printer_user_states")
