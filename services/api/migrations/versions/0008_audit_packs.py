"""Add hash-chained audit records, transcript persistence, and pack metadata."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0008_audit_packs"
down_revision = "0007_call_streams"
branch_labels = None
depends_on = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
GENESIS_HASH = "0" * 64


def upgrade():
    op.add_column(
        "score_events",
        sa.Column("model_version", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "score_events",
        sa.Column(
            "feature_values",
            json_type,
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.create_table(
        "model_versions",
        sa.Column("model_name", sa.String(length=80), primary_key=True),
        sa.Column("version", sa.String(length=80), primary_key=True),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column("details", json_type, nullable=False, server_default=sa.text("'{}'")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_table(
        "audit_chain_state",
        sa.Column("state_id", sa.Integer(), primary_key=True),
        sa.Column("head_sequence", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("head_hash", sa.String(length=64), nullable=False),
    )
    op.execute(
        "INSERT INTO audit_chain_state (state_id, head_sequence, head_hash) "
        f"VALUES (1, 0, '{GENESIS_HASH}')"
    )
    op.create_table(
        "audit_log",
        sa.Column("sequence", sa.BigInteger(), primary_key=True),
        sa.Column("audit_id", sa.String(length=36), nullable=False, unique=True),
        sa.Column("signal_id", sa.String(length=36), nullable=True),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("payload", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
    )
    op.create_index(
        "ix_audit_log_signal_sequence",
        "audit_log",
        ["signal_id", "sequence"],
    )
    op.create_table(
        "transcripts",
        sa.Column("transcript_event_id", sa.String(length=36), primary_key=True),
        sa.Column("signal_id", sa.String(length=36), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("transcript", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("available", sa.Boolean(), nullable=False),
        sa.Column("life_threat_override", sa.Boolean(), nullable=False),
        sa.Column("payload", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_transcripts_signal_created",
        "transcripts",
        ["signal_id", "created_at"],
    )
    op.execute(
        """
        CREATE FUNCTION prevent_audit_log_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE FUNCTION prevent_transcript_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'transcripts is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER transcripts_append_only
        BEFORE UPDATE OR DELETE ON transcripts
        FOR EACH ROW EXECUTE FUNCTION prevent_transcript_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_log_append_only
        BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation()
        """
    )


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS transcripts_append_only ON transcripts")
    op.execute("DROP FUNCTION IF EXISTS prevent_transcript_mutation()")
    op.drop_index("ix_transcripts_signal_created", table_name="transcripts")
    op.drop_table("transcripts")
    op.execute("DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation()")
    op.drop_index("ix_audit_log_signal_sequence", table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_table("audit_chain_state")
    op.drop_table("model_versions")
    op.drop_column("score_events", "feature_values")
    op.drop_column("score_events", "model_version")
