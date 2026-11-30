"""Create initial printer monitoring tables."""

from alembic import op

from app.database import Base
from app import models  # noqa: F401

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

# This revision predates the user log tables.
_TABLES = (
    "alert_episodes",
    "app_settings",
    "notification_deliveries",
    "poll_runs",
    "printers",
    "replacement_candidates",
    "replacement_records",
    "supply_readings",
)


def upgrade() -> None:
    Base.metadata.create_all(
        bind=op.get_bind(), tables=[Base.metadata.tables[name] for name in _TABLES]
    )


def downgrade() -> None:
    Base.metadata.drop_all(
        bind=op.get_bind(), tables=[Base.metadata.tables[name] for name in _TABLES]
    )
