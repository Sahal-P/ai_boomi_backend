"""The evening check-in: its offer, its opt-in and its once-a-day send claims.

docs/evening-round/contract.md. Additive only: two nullable binding columns, two wider prompt
purposes, one wider delivery kind (the offer after a reply) and one claim table holding dates,
kinds and delivery states. No message text, figure, payee name or phone number column is
introduced. The downgrade drops what this adds; the sends' words stay in the kept messages.
"""

import sqlalchemy as sa
from alembic import op

revision = "0026_evening_checkin"
down_revision = "0025_razorpay"
branch_labels = None
depends_on = None

PURPOSES = (
    "'consent','confirm','change_amount','undo','due_paid','due_repeat','reminder_opt_in',"
    "'web_login','link','saved','pick_item','pick_category','checkin_opt_in','coach_opt_in',"
    "'advisor_changes','advisor_undo'"
)
KINDS = "'text','audio','interactive','reminder'"


def replace(table: str, name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)


def upgrade() -> None:
    op.add_column(
        "whatsapp_bindings",
        sa.Column("evening_offered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "whatsapp_bindings",
        sa.Column("evening_opt_in_at", sa.DateTime(timezone=True), nullable=True),
    )
    replace("whatsapp_prompts", "purpose", f"purpose IN ({PURPOSES},'evening_opt_in','evening')")
    replace("whatsapp_deliveries", "kind", f"kind IN ({KINDS},'offer')")
    op.create_table(
        "whatsapp_evening_sends",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("binding_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("via", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("outbound_message_id", sa.Text(), nullable=True),
        sa.Column("provider_status", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('evening','weekly')", name=op.f("ck_whatsapp_evening_sends_kind")
        ),
        sa.CheckConstraint(
            "via IN ('message','template')", name=op.f("ck_whatsapp_evening_sends_via")
        ),
        sa.CheckConstraint(
            "state IN ('sending','sent','failed','unknown')",
            name=op.f("ck_whatsapp_evening_sends_state"),
        ),
        sa.CheckConstraint(
            "provider_status IN ('sent','delivered','read','failed')",
            name=op.f("ck_whatsapp_evening_sends_status"),
        ),
        sa.ForeignKeyConstraint(
            ["binding_id"],
            ["whatsapp_bindings.id"],
            name=op.f("fk_whatsapp_evening_sends_binding_id_whatsapp_bindings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_whatsapp_evening_sends")),
        sa.UniqueConstraint("binding_id", "day", name=op.f("uq_whatsapp_evening_sends_binding_id")),
        sa.UniqueConstraint(
            "outbound_message_id", name=op.f("uq_whatsapp_evening_sends_outbound_message_id")
        ),
    )


def downgrade() -> None:
    op.drop_table("whatsapp_evening_sends")
    # Offers already sent and pending evening buttons only; the older checks cannot hold them.
    op.execute("DELETE FROM whatsapp_deliveries WHERE kind = 'offer'")
    replace("whatsapp_deliveries", "kind", f"kind IN ({KINDS})")
    op.execute("DELETE FROM whatsapp_prompts WHERE purpose IN ('evening_opt_in','evening')")
    replace("whatsapp_prompts", "purpose", f"purpose IN ({PURPOSES})")
    op.drop_column("whatsapp_bindings", "evening_opt_in_at")
    op.drop_column("whatsapp_bindings", "evening_offered_at")
