"""Store Razorpay mandates, invoice references, and durable webhook delivery markers."""

import sqlalchemy as sa
from alembic import op

revision = "0025_razorpay"
down_revision = "0024_record_changes"
branch_labels = None
depends_on = None

LEGACY_MANDATE = "(mandate_payuid IS NOT NULL AND mandate_kind IS NOT NULL)"
OPEN = "status NOT IN ('cancelled','completed','expired')"


def mandate(condition: str) -> None:
    name = op.f("ck_subscriptions_mandate")
    op.drop_constraint(name, "subscriptions", type_="check")
    op.create_check_constraint(name, "subscriptions", "renewal <> 'autopay' OR " + condition)


def upgrade() -> None:
    op.create_table(
        "razorpay_enrollments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("subscription_id", sa.Text(), unique=True, nullable=False),
        sa.Column("plan_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_via", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_charge_at", sa.DateTime(timezone=True)),
        sa.Column("next_check_at", sa.DateTime(timezone=True)),
        sa.Column("paid_invoices", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index(
        "ix_razorpay_enrollments_one_open",
        "razorpay_enrollments",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text(OPEN),
    )
    op.create_index(
        "ix_razorpay_enrollments_next_check_at", "razorpay_enrollments", ["next_check_at"]
    )
    op.create_table(
        "razorpay_events",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "enrollment_id",
            sa.Uuid(),
            sa.ForeignKey("razorpay_enrollments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_razorpay_events_pending",
        "razorpay_events",
        ["enrollment_id"],
        postgresql_where=sa.text("processed_at IS NULL"),
    )
    for table, column in (
        ("subscriptions", "razorpay_subscription_id"),
        ("billing_payments", "razorpay_invoice_id"),
        ("billing_payments", "razorpay_payment_id"),
    ):
        op.add_column(table, sa.Column(column, sa.Text()))
        op.create_unique_constraint(op.f(f"uq_{table}_{column}"), table, [column])
    mandate("razorpay_subscription_id IS NOT NULL OR " + LEGACY_MANDATE)


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM razorpay_enrollments)")
    ) or op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM billing_payments WHERE razorpay_invoice_id IS NOT NULL)"
        )
    ):
        raise RuntimeError("Razorpay billing data exists")
    mandate(LEGACY_MANDATE)
    for table, column in (
        ("subscriptions", "razorpay_subscription_id"),
        ("billing_payments", "razorpay_invoice_id"),
        ("billing_payments", "razorpay_payment_id"),
    ):
        op.drop_column(table, column)
    op.drop_table("razorpay_events")
    op.drop_table("razorpay_enrollments")
