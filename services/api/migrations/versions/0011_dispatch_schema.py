"""Adapt dispatch records to the existing call-stream schema."""

from alembic import op
import sqlalchemy as sa

revision = "0011_dispatch_schema"
down_revision = "0010_crypto_agility"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "operators",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("username", sa.String(length=100), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("role", sa.String(length=40), nullable=False),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("password_hash", sa.String(length=255)),
        sa.Column("password_changed_at", sa.DateTime(timezone=True)),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "role IN ('dispatcher', 'admin')",
            name="ck_operators_role",
        ),
    )

    op.add_column(
        "calls",
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("UPDATE calls SET received_at = created_at WHERE received_at IS NULL")
    op.alter_column(
        "calls",
        "received_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )
    op.add_column("calls", sa.Column("incident_category", sa.String(length=80)))
    op.add_column(
        "calls",
        sa.Column(
            "dispatch_status",
            sa.String(length=50),
            nullable=False,
            server_default="open",
        ),
    )
    op.add_column("calls", sa.Column("priority", sa.String(length=50)))
    op.add_column(
        "calls",
        sa.Column("assigned_operator_id", sa.String(length=36), nullable=True),
    )
    op.create_foreign_key(
        "fk_calls_assigned_operator_id_operators",
        "calls",
        "operators",
        ["assigned_operator_id"],
        ["id"],
    )
    op.add_column("calls", sa.Column("closed_at", sa.DateTime(timezone=True)))
    op.add_column("calls", sa.Column("caller_name", sa.String(length=255)))
    op.add_column("calls", sa.Column("caller_phone", sa.String(length=30)))
    op.create_index("ix_calls_assigned_operator", "calls", ["assigned_operator_id"])
    op.create_index("ix_calls_dispatch_status", "calls", ["dispatch_status"])
    op.create_index("ix_calls_priority", "calls", ["priority"])
    op.create_index("ix_calls_received_at", "calls", ["received_at"])

    op.create_table(
        "evidence",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("call_id", sa.String(length=36), nullable=False),
        sa.Column("evidence_type", sa.String(length=30), nullable=False),
        sa.Column("storage_reference", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64)),
        sa.Column("content_type", sa.String(length=120)),
        sa.Column("file_size_bytes", sa.BigInteger()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.call_id"],
            name="fk_evidence_call_id_calls",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "evidence_type IN ('photo', 'audio', 'video', 'document', 'transcript', 'other')",
            name="ck_evidence_type",
        ),
        sa.CheckConstraint(
            "file_size_bytes IS NULL OR file_size_bytes >= 0",
            name="ck_evidence_file_size",
        ),
    )
    op.create_index("ix_evidence_call_id", "evidence", ["call_id"])

    op.create_table(
        "locations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("call_id", sa.String(length=36), nullable=False),
        sa.Column("location_source", sa.String(length=30), nullable=False),
        sa.Column("accuracy_meters", sa.Float()),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.call_id"],
            name="fk_locations_call_id_calls",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "location_source IN ('gps', 'cell_sector', 'operator_entered', 'derived')",
            name="ck_locations_source",
        ),
        sa.CheckConstraint(
            "accuracy_meters IS NULL OR accuracy_meters >= 0",
            name="ck_locations_accuracy",
        ),
    )
    op.execute(
        "ALTER TABLE locations ADD COLUMN point geography(Point,4326)"
    )
    op.create_index("ix_locations_call_id", "locations", ["call_id"])
    op.execute("CREATE INDEX ix_locations_point ON locations USING GIST (point)")

    op.create_table(
        "call_transcripts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("call_id", sa.String(length=36), nullable=False),
        sa.Column("evidence_id", sa.String(length=36)),
        sa.Column("transcript_text", sa.Text(), nullable=False),
        sa.Column("language_code", sa.String(length=20)),
        sa.Column("provider", sa.String(length=100)),
        sa.Column("model_version", sa.String(length=100)),
        sa.Column("confidence", sa.Float()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.call_id"],
            name="fk_call_transcripts_call_id_calls",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id"],
            ["evidence.id"],
            name="fk_call_transcripts_evidence_id_evidence",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_call_transcripts_confidence",
        ),
    )
    op.create_index("ix_call_transcripts_call_id", "call_transcripts", ["call_id"])
    op.create_index(
        "ix_call_transcripts_evidence_id", "call_transcripts", ["evidence_id"]
    )

    op.add_column(
        "score_events",
        sa.Column(
            "scorer_type",
            sa.String(length=30),
            nullable=False,
            server_default="rules",
        ),
    )


def downgrade():
    op.drop_column("score_events", "scorer_type")
    op.drop_index("ix_call_transcripts_evidence_id", table_name="call_transcripts")
    op.drop_index("ix_call_transcripts_call_id", table_name="call_transcripts")
    op.drop_table("call_transcripts")
    op.drop_index("ix_locations_point", table_name="locations")
    op.drop_index("ix_locations_call_id", table_name="locations")
    op.drop_table("locations")
    op.drop_index("ix_evidence_call_id", table_name="evidence")
    op.drop_table("evidence")
    op.drop_index("ix_calls_received_at", table_name="calls")
    op.drop_index("ix_calls_priority", table_name="calls")
    op.drop_index("ix_calls_dispatch_status", table_name="calls")
    op.drop_index("ix_calls_assigned_operator", table_name="calls")
    op.drop_constraint(
        "fk_calls_assigned_operator_id_operators",
        "calls",
        type_="foreignkey",
    )
    op.drop_column("calls", "caller_phone")
    op.drop_column("calls", "caller_name")
    op.drop_column("calls", "closed_at")
    op.drop_column("calls", "assigned_operator_id")
    op.drop_column("calls", "priority")
    op.drop_column("calls", "dispatch_status")
    op.drop_column("calls", "incident_category")
    op.drop_column("calls", "received_at")
    op.drop_table("operators")
