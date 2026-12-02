"""Allow an operator to override one household's Premium trial end."""

import sqlalchemy as sa
from alembic import op

revision = "0027_trial_end_override"
down_revision = "0026_evening_checkin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("trial_end_override", sa.DateTime(timezone=True)))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM users WHERE trial_end_override IS NOT NULL)")
    ):
        raise RuntimeError("Clear household trial overrides before downgrading")
    op.drop_column("users", "trial_end_override")
