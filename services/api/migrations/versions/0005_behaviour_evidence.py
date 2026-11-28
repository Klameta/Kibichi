"""Persist account, decision, and text-embedding evidence."""

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

revision = "0005_behaviour_evidence"
down_revision = "0004_place_profiles"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "accounts",
        sa.Column("account_id", sa.String(length=128), primary_key=True),
        sa.Column(
            "registration_level",
            sa.String(length=32),
            nullable=False,
            server_default="anonymous",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.add_column(
        "api_devices",
        sa.Column("account_id", sa.String(length=128), nullable=True),
    )
    op.create_foreign_key(
        "fk_api_devices_account_id_accounts",
        "api_devices",
        "accounts",
        ["account_id"],
        ["account_id"],
    )
    op.add_column(
        "api_devices",
        sa.Column(
            "attestation_status",
            sa.String(length=32),
            nullable=False,
            server_default="unknown",
        ),
    )
    op.add_column(
        "api_devices",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    op.create_table(
        "decisions",
        sa.Column("decision_id", sa.String(length=36), primary_key=True),
        sa.Column("signal_id", sa.String(length=36), nullable=True),
        sa.Column("account_id", sa.String(length=128), nullable=True),
        sa.Column("device_id", sa.String(length=128), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["signal_id"], ["signals.signal_id"]),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.account_id"]),
        sa.ForeignKeyConstraint(["device_id"], ["api_devices.device_id"]),
    )
    op.create_index(
        "ix_decisions_account_created",
        "decisions",
        ["account_id", "created_at"],
    )
    op.create_index(
        "ix_decisions_device_created",
        "decisions",
        ["device_id", "created_at"],
    )

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column(
        "signals",
        sa.Column("text_embedding", Vector(384), nullable=True),
    )
    op.execute(
        "CREATE INDEX ix_signals_text_embedding_cosine "
        "ON signals USING hnsw (text_embedding vector_cosine_ops)"
    )


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_signals_text_embedding_cosine")
    op.drop_column("signals", "text_embedding")
    op.drop_index("ix_decisions_device_created", table_name="decisions")
    op.drop_index("ix_decisions_account_created", table_name="decisions")
    op.drop_table("decisions")
    op.drop_column("api_devices", "created_at")
    op.drop_column("api_devices", "attestation_status")
    op.drop_constraint(
        "fk_api_devices_account_id_accounts",
        "api_devices",
        type_="foreignkey",
    )
    op.drop_column("api_devices", "account_id")
    op.drop_table("accounts")
