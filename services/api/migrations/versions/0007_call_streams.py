"""Persist call-stream state and append-only scoring events."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_call_streams"
down_revision = "0006_place_profile_names"
branch_labels = None
depends_on = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    op.create_table(
        "calls",
        sa.Column("call_id", sa.String(length=36), primary_key=True),
        sa.Column(
            "device_id",
            sa.String(length=128),
            sa.ForeignKey("api_devices.device_id"),
            nullable=False,
        ),
        sa.Column("call_metadata", json_type, nullable=True),
        sa.Column("last_seq", sa.BigInteger(), nullable=False, server_default="-1"),
        sa.Column("audio_chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="open"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_calls_device_created", "calls", ["device_id", "created_at"])

    op.create_table(
        "score_events",
        sa.Column("score_event_id", sa.String(length=36), primary_key=True),
        sa.Column(
            "call_id",
            sa.String(length=36),
            sa.ForeignKey("calls.call_id"),
            nullable=False,
        ),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("label", sa.String(length=32), nullable=False),
        sa.Column("trigger", sa.String(length=32), nullable=False),
        sa.Column("reasons", json_type, nullable=False),
        sa.Column("missing_groups", json_type, nullable=False),
        sa.Column("config_version", sa.String(length=80), nullable=True),
        sa.Column("input_snapshot", json_type, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_score_events_call_created",
        "score_events",
        ["call_id", "created_at"],
    )
    op.execute(
        """
        CREATE FUNCTION prevent_score_event_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'score_events is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER score_events_append_only
        BEFORE UPDATE OR DELETE ON score_events
        FOR EACH ROW EXECUTE FUNCTION prevent_score_event_mutation()
        """
    )


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS score_events_append_only ON score_events")
    op.execute("DROP FUNCTION IF EXISTS prevent_score_event_mutation()")
    op.drop_index("ix_score_events_call_created", table_name="score_events")
    op.drop_table("score_events")
    op.drop_index("ix_calls_device_created", table_name="calls")
    op.drop_table("calls")
