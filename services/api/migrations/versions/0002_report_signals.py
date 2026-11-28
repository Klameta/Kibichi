"""Persist submitted reports and idempotency responses."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_report_signals"
down_revision = "0001_scaffold_seed_tables"
branch_labels = None
depends_on = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    op.create_table(
        "api_devices",
        sa.Column("device_id", sa.String(length=128), primary_key=True),
        sa.Column("public_key", sa.LargeBinary(length=32), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.create_table(
        "signals",
        sa.Column("signal_id", sa.String(length=36), primary_key=True),
        sa.Column(
            "device_id",
            sa.String(length=128),
            nullable=False,
        ),
        sa.Column("nonce", sa.String(length=128), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("payload", json_type, nullable=False),
        sa.Column("flags", json_type, nullable=False),
        sa.Column("scoring_evidence", json_type, nullable=False),
    )
    op.create_index(
        "ix_signals_device_observed_at",
        "signals",
        ["device_id", "observed_at"],
    )
    op.create_table(
        "report_idempotency",
        sa.Column("idempotency_key", sa.String(length=255), primary_key=True),
        sa.Column(
            "signal_id",
            sa.String(length=36),
            sa.ForeignKey("signals.signal_id"),
            nullable=True,
        ),
        sa.Column("response", json_type, nullable=True),
        sa.Column("event", json_type, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )


def downgrade():
    op.drop_table("report_idempotency")
    op.drop_index("ix_signals_device_observed_at", table_name="signals")
    op.drop_table("signals")
    op.drop_table("api_devices")
