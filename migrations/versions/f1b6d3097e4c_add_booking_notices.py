"""Add the private booking notice journal; do not infer legacy delivery."""

import sqlalchemy as sa
from alembic import op

revision = "f1b6d3097e4c"
down_revision = "ab40e2aa712c"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "booking_notices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bot_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "appointment_id",
            sa.Integer(),
            sa.ForeignKey("appointments.id"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("operation_update_id", sa.BigInteger()),
        sa.Column("master_id", sa.BigInteger()),
        sa.Column("recipient_id", sa.BigInteger()),
        sa.Column("content", sa.String(4096)),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(24)),
        sa.Column("generation", sa.String(32)),
        sa.Column("claim_id", sa.String(32)),
        sa.Column("message_id", sa.BigInteger()),
        sa.Column("reviewed_by", sa.BigInteger()),
        sa.Column("reviewed_at", sa.DateTime()),
        sa.Column(
            "created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ("bot_id", "operation_update_id"),
            ("booking_operations.bot_id", "booking_operations.update_id"),
        ),
        sa.UniqueConstraint(
            "bot_id", "appointment_id", "kind", name="uq_booking_notice_semantic"
        ),
        sa.CheckConstraint(
            "kind IN ('confirmed','rejected','reminder')", name="ck_booking_notice_kind"
        ),
        sa.CheckConstraint(
            "state IN ('needs_notice','sending','api_accepted','failed','unknown','not_sent')",
            name="ck_booking_notice_state",
        ),
    )
    op.create_index(
        "ix_booking_notice_state", "booking_notices", ["bot_id", "state", "id"]
    )


def downgrade():
    raise RuntimeError("Booking notice history must not be discarded")
