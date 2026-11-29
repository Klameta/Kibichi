"""Support versioned device keys and signed audit-chain entries."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0010_crypto_agility"
down_revision = "0009_admin_config_approval"
branch_labels = None
depends_on = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    op.alter_column(
        "api_devices",
        "public_key",
        existing_type=sa.LargeBinary(length=32),
        type_=sa.LargeBinary(),
        existing_nullable=False,
    )
    op.add_column(
        "api_devices",
        sa.Column(
            "public_key_alg",
            sa.String(length=64),
            nullable=False,
            server_default="ED25519",
        ),
    )
    op.add_column(
        "api_devices",
        sa.Column(
            "public_key_kid",
            sa.String(length=112),
            nullable=False,
            server_default="legacy-device",
        ),
    )
    op.add_column(
        "api_devices", sa.Column("previous_public_key", sa.LargeBinary(), nullable=True)
    )
    op.add_column(
        "api_devices",
        sa.Column("previous_public_key_alg", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "api_devices",
        sa.Column("previous_public_key_kid", sa.String(length=112), nullable=True),
    )
    op.add_column("audit_log", sa.Column("signatures", json_type, nullable=True))
    op.create_table(
        "crypto_rewrap_state",
        sa.Column("job_id", sa.String(length=80), primary_key=True),
        sa.Column(
            "phase", sa.String(length=32), nullable=False, server_default="signals"
        ),
        sa.Column("last_record_id", sa.String(length=36), nullable=True),
        sa.Column("completed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )


def downgrade():
    op.drop_table("crypto_rewrap_state")
    op.drop_column("audit_log", "signatures")
    op.drop_column("api_devices", "previous_public_key_kid")
    op.drop_column("api_devices", "previous_public_key_alg")
    op.drop_column("api_devices", "previous_public_key")
    op.drop_column("api_devices", "public_key_kid")
    op.drop_column("api_devices", "public_key_alg")
    op.alter_column(
        "api_devices",
        "public_key",
        existing_type=sa.LargeBinary(),
        type_=sa.LargeBinary(length=32),
        existing_nullable=False,
    )
