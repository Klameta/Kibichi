import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.compiler import compiles
from pgvector.sqlalchemy import Vector

metadata = sa.MetaData()
json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
embedding_type = sa.JSON().with_variant(Vector(384), "postgresql")


class GeographyPoint(sa.types.UserDefinedType):
    cache_ok = True


@compiles(GeographyPoint)
def compile_geography_point(element, compiler, **kw):
    return "geography(Point,4326)"


@compiles(GeographyPoint, "sqlite")
def compile_sqlite_geography_point(element, compiler, **kw):
    return "TEXT"


accounts = sa.Table(
    "accounts",
    metadata,
    sa.Column("account_id", sa.String(128), primary_key=True),
    sa.Column(
        "registration_level", sa.String(32), nullable=False, server_default="anonymous"
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
)

devices = sa.Table(
    "api_devices",
    metadata,
    sa.Column("device_id", sa.String(128), primary_key=True),
    sa.Column("public_key", sa.LargeBinary, nullable=False),
    sa.Column(
        "public_key_alg", sa.String(64), nullable=False, server_default="ED25519"
    ),
    sa.Column(
        "public_key_kid", sa.String(112), nullable=False, server_default="legacy-device"
    ),
    sa.Column("previous_public_key", sa.LargeBinary),
    sa.Column("previous_public_key_alg", sa.String(64)),
    sa.Column("previous_public_key_kid", sa.String(112)),
    sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column("account_id", sa.String(128), sa.ForeignKey("accounts.account_id")),
    sa.Column(
        "attestation_status", sa.String(32), nullable=False, server_default="unknown"
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
)

signals = sa.Table(
    "signals",
    metadata,
    sa.Column("signal_id", sa.String(36), primary_key=True),
    sa.Column(
        "device_id",
        sa.String(128),
        nullable=False,
    ),
    sa.Column("nonce", sa.String(128), nullable=False),
    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column(
        "received_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.Column("payload", json_type, nullable=False),
    sa.Column("flags", json_type, nullable=False),
    sa.Column("scoring_evidence", json_type, nullable=False),
    sa.Column("text_embedding", embedding_type),
)
sa.Index("ix_signals_device_observed_at", signals.c.device_id, signals.c.observed_at)

decisions = sa.Table(
    "decisions",
    metadata,
    sa.Column("decision_id", sa.String(36), primary_key=True),
    sa.Column("signal_id", sa.String(36), sa.ForeignKey("signals.signal_id")),
    sa.Column("account_id", sa.String(128), sa.ForeignKey("accounts.account_id")),
    sa.Column("device_id", sa.String(128), sa.ForeignKey("api_devices.device_id")),
    sa.Column("outcome", sa.String(32), nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
)
sa.Index("ix_decisions_account_created", decisions.c.account_id, decisions.c.created_at)
sa.Index("ix_decisions_device_created", decisions.c.device_id, decisions.c.created_at)

report_idempotency = sa.Table(
    "report_idempotency",
    metadata,
    sa.Column("idempotency_key", sa.String(255), primary_key=True),
    sa.Column(
        "signal_id",
        sa.String(36),
        sa.ForeignKey("signals.signal_id"),
        nullable=True,
    ),
    sa.Column("response", json_type, nullable=True),
    sa.Column("event", json_type, nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
)

config_versions = sa.Table(
    "config_versions",
    metadata,
    sa.Column("config_name", sa.String(80), primary_key=True),
    sa.Column("version", sa.String(80), primary_key=True),
    sa.Column("checksum", sa.String(64), nullable=False),
    sa.Column("configuration", json_type, nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.Column("status", sa.String(32), nullable=False, server_default="active"),
    sa.Column("submitted_by", sa.String(128)),
    sa.Column("approved_by", sa.String(128)),
    sa.Column("approved_at", sa.DateTime(timezone=True)),
    sa.Column("previous_version", sa.String(80)),
    sa.Column("evaluation_metrics", json_type),
)
sa.Index(
    "uq_config_versions_one_pending_scoring",
    config_versions.c.config_name,
    unique=True,
    postgresql_where=sa.and_(
        config_versions.c.config_name == "scoring",
        config_versions.c.status == "pending_approval",
    ),
    sqlite_where=sa.and_(
        config_versions.c.config_name == "scoring",
        config_versions.c.status == "pending_approval",
    ),
)

place_profiles = sa.Table(
    "place_profiles",
    metadata,
    sa.Column("h3_index", sa.String(15), primary_key=True),
    sa.Column("building_types", json_type, nullable=False),
    sa.Column("land_use", json_type, nullable=False),
    sa.Column("osm_names", json_type, nullable=False, server_default=sa.text("'[]'")),
    sa.Column("population_density", sa.Float),
    sa.Column("population_samples", sa.Integer, nullable=False, server_default="0"),
    sa.Column("osm_feature_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("osm_covered", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
)

operators = sa.Table(
    "operators",
    metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("username", sa.String(100), nullable=False, unique=True),
    sa.Column("display_name", sa.String(160), nullable=False),
    sa.Column("role", sa.String(40), nullable=False),
    sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.Column("password_hash", sa.String(255)),
    sa.Column("password_changed_at", sa.DateTime(timezone=True)),
    sa.Column("last_login_at", sa.DateTime(timezone=True)),
    sa.CheckConstraint("role IN ('dispatcher', 'admin')", name="ck_operators_role"),
)

calls = sa.Table(
    "calls",
    metadata,
    sa.Column("call_id", sa.String(36), primary_key=True),
    sa.Column(
        "device_id",
        sa.String(128),
        sa.ForeignKey("api_devices.device_id"),
        nullable=False,
    ),
    sa.Column("call_metadata", json_type),
    sa.Column("last_seq", sa.BigInteger, nullable=False, server_default="-1"),
    sa.Column("audio_chunk_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("status", sa.String(32), nullable=False, server_default="open"),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.Column(
        "received_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.Column("incident_category", sa.String(80)),
    sa.Column(
        "dispatch_status", sa.String(50), nullable=False, server_default="open"
    ),
    sa.Column("priority", sa.String(50)),
    sa.Column("assigned_operator_id", sa.String(36), sa.ForeignKey("operators.id")),
    sa.Column("closed_at", sa.DateTime(timezone=True)),
    sa.Column("caller_name", sa.String(255)),
    sa.Column("caller_phone", sa.String(30)),
)
sa.Index("ix_calls_device_created", calls.c.device_id, calls.c.created_at)
sa.Index("ix_calls_assigned_operator", calls.c.assigned_operator_id)
sa.Index("ix_calls_dispatch_status", calls.c.dispatch_status)
sa.Index("ix_calls_priority", calls.c.priority)
sa.Index("ix_calls_received_at", calls.c.received_at)

evidence = sa.Table(
    "evidence",
    metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column(
        "call_id",
        sa.String(36),
        sa.ForeignKey("calls.call_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("evidence_type", sa.String(30), nullable=False),
    sa.Column("storage_reference", sa.Text, nullable=False),
    sa.Column("content_sha256", sa.String(64)),
    sa.Column("content_type", sa.String(120)),
    sa.Column("file_size_bytes", sa.BigInteger),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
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
sa.Index("ix_evidence_call_id", evidence.c.call_id)

locations = sa.Table(
    "locations",
    metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column(
        "call_id",
        sa.String(36),
        sa.ForeignKey("calls.call_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("location_source", sa.String(30), nullable=False),
    sa.Column("point", GeographyPoint()),
    sa.Column("accuracy_meters", sa.Float),
    sa.Column(
        "observed_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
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
sa.Index("ix_locations_call_id", locations.c.call_id)
sa.Index(
    "ix_locations_point",
    locations.c.point,
    postgresql_using="gist",
)

call_transcripts = sa.Table(
    "call_transcripts",
    metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column(
        "call_id",
        sa.String(36),
        sa.ForeignKey("calls.call_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "evidence_id",
        sa.String(36),
        sa.ForeignKey("evidence.id", ondelete="RESTRICT"),
    ),
    sa.Column("transcript_text", sa.Text, nullable=False),
    sa.Column("language_code", sa.String(20)),
    sa.Column("provider", sa.String(100)),
    sa.Column("model_version", sa.String(100)),
    sa.Column("confidence", sa.Float),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.CheckConstraint(
        "confidence IS NULL OR confidence BETWEEN 0 AND 1",
        name="ck_call_transcripts_confidence",
    ),
)
sa.Index("ix_call_transcripts_call_id", call_transcripts.c.call_id)
sa.Index("ix_call_transcripts_evidence_id", call_transcripts.c.evidence_id)

score_events = sa.Table(
    "score_events",
    metadata,
    sa.Column("score_event_id", sa.String(36), primary_key=True),
    sa.Column("call_id", sa.String(36), sa.ForeignKey("calls.call_id"), nullable=False),
    sa.Column("score", sa.Float, nullable=False),
    sa.Column("label", sa.String(32), nullable=False),
    sa.Column("scorer_type", sa.String(30), nullable=False, server_default="rules"),
    sa.Column("trigger", sa.String(32), nullable=False),
    sa.Column("reasons", json_type, nullable=False),
    sa.Column("missing_groups", json_type, nullable=False),
    sa.Column("config_version", sa.String(80)),
    sa.Column("model_version", sa.String(80)),
    sa.Column(
        "feature_values", json_type, nullable=False, server_default=sa.text("'{}'")
    ),
    sa.Column("input_snapshot", json_type, nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
)
sa.Index(
    "ix_score_events_call_created", score_events.c.call_id, score_events.c.created_at
)

model_versions = sa.Table(
    "model_versions",
    metadata,
    sa.Column("model_name", sa.String(80), primary_key=True),
    sa.Column("version", sa.String(80), primary_key=True),
    sa.Column("checksum", sa.String(64), nullable=False),
    sa.Column("details", json_type, nullable=False, server_default=sa.text("'{}'")),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
)

audit_chain_state = sa.Table(
    "audit_chain_state",
    metadata,
    sa.Column("state_id", sa.Integer, primary_key=True),
    sa.Column("head_sequence", sa.BigInteger, nullable=False, server_default="0"),
    sa.Column("head_hash", sa.String(64), nullable=False),
)

crypto_rewrap_state = sa.Table(
    "crypto_rewrap_state",
    metadata,
    sa.Column("job_id", sa.String(80), primary_key=True),
    sa.Column("phase", sa.String(32), nullable=False, server_default="signals"),
    sa.Column("last_record_id", sa.String(36)),
    sa.Column("completed", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
)

audit_log = sa.Table(
    "audit_log",
    metadata,
    sa.Column("sequence", sa.BigInteger, primary_key=True),
    sa.Column("audit_id", sa.String(36), nullable=False, unique=True),
    sa.Column("signal_id", sa.String(36), nullable=True),
    sa.Column("actor", sa.String(128), nullable=False),
    sa.Column("action", sa.String(80), nullable=False),
    sa.Column("payload", json_type, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("prev_hash", sa.String(64), nullable=False),
    sa.Column("payload_hash", sa.String(64), nullable=False),
    sa.Column("signatures", json_type),
)
sa.Index("ix_audit_log_signal_sequence", audit_log.c.signal_id, audit_log.c.sequence)

transcripts = sa.Table(
    "transcripts",
    metadata,
    sa.Column("transcript_event_id", sa.String(36), primary_key=True),
    sa.Column("signal_id", sa.String(36), nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("transcript", sa.Text, nullable=False),
    sa.Column("language", sa.String(16)),
    sa.Column("available", sa.Boolean, nullable=False),
    sa.Column("life_threat_override", sa.Boolean, nullable=False),
    sa.Column("payload", json_type, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)
sa.Index(
    "ix_transcripts_signal_created", transcripts.c.signal_id, transcripts.c.created_at
)
