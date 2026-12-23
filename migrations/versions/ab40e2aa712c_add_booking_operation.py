"""Add private booking operation receipts."""

import sqlalchemy as sa
from alembic import op

revision = "ab40e2aa712c"
down_revision = "6d3e5b8a2c41"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "booking_operations",
        sa.Column("bot_id", sa.BigInteger(), nullable=False),
        sa.Column("update_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("generation", sa.String(32), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("appointment_id", sa.Integer(), sa.ForeignKey("appointments.id")),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("bot_id", "update_id"),
    )
    op.create_index(
        "ix_booking_operations_actor", "booking_operations", ["bot_id", "actor_id"]
    )


def downgrade():
    raise RuntimeError("Booking operation receipts must not be discarded")
