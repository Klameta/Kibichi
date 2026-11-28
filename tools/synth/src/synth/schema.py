import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

metadata = sa.MetaData()
json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

cell_sites = sa.Table(
    "synth_cell_sites",
    metadata,
    sa.Column("site_id", sa.String(32), primary_key=True),
    sa.Column("grid_q", sa.Integer, nullable=False),
    sa.Column("grid_r", sa.Integer, nullable=False),
    sa.Column("latitude", sa.Float, nullable=False),
    sa.Column("longitude", sa.Float, nullable=False),
    sa.Column("azimuth_degrees", sa.Integer, nullable=False),
    sa.Column("beamwidth_degrees", sa.Integer, nullable=False),
    sa.Column("radius_m", sa.Integer, nullable=False),
    sa.Column("is_synthetic", sa.Boolean, nullable=False),
    sa.Column("seed", sa.Integer, nullable=False),
)

accounts = sa.Table(
    "synth_accounts",
    metadata,
    sa.Column("account_id", sa.String(32), primary_key=True),
    sa.Column("registration_level", sa.String(32), nullable=False),
    sa.Column("created_offset_seconds", sa.Integer, nullable=False),
    sa.Column("is_synthetic", sa.Boolean, nullable=False),
    sa.Column("seed", sa.Integer, nullable=False),
)

devices = sa.Table(
    "synth_devices",
    metadata,
    sa.Column("device_id", sa.String(32), primary_key=True),
    sa.Column("account_id", sa.String(32), sa.ForeignKey("synth_accounts.account_id"), nullable=False),
    sa.Column("platform", sa.String(32), nullable=False),
    sa.Column("model_family", sa.String(32), nullable=False),
    sa.Column("is_synthetic", sa.Boolean, nullable=False),
    sa.Column("seed", sa.Integer, nullable=False),
)

calls = sa.Table(
    "synth_calls",
    metadata,
    sa.Column("call_id", sa.String(32), primary_key=True),
    sa.Column("account_id", sa.String(32), sa.ForeignKey("synth_accounts.account_id"), nullable=False),
    sa.Column("device_id", sa.String(32), sa.ForeignKey("synth_devices.device_id"), nullable=False),
    sa.Column("site_id", sa.String(32), sa.ForeignKey("synth_cell_sites.site_id"), nullable=False),
    sa.Column("scenario", sa.String(40), nullable=False),
    sa.Column("label", sa.String(20), nullable=False),
    sa.Column("language", sa.String(2), nullable=False),
    sa.Column("transcript", sa.Text, nullable=False),
    sa.Column("audio_path", sa.String(512)),
    sa.Column("caller_latitude", sa.Float, nullable=False),
    sa.Column("caller_longitude", sa.Float, nullable=False),
    sa.Column("reported_latitude", sa.Float, nullable=False),
    sa.Column("reported_longitude", sa.Float, nullable=False),
    sa.Column("speech_traits", json_type, nullable=False),
    sa.Column("voice_source", sa.String(40), nullable=False),
    sa.Column("synthetic_voice", sa.Boolean, nullable=False),
    sa.Column("real_person_cloned", sa.Boolean, nullable=False),
    sa.Column("audio_rendered", sa.Boolean, nullable=False),
    sa.Column("background_noise_added", sa.Boolean, nullable=False),
    sa.Column("interrupted_audio", sa.Boolean, nullable=False),
    sa.Column("is_synthetic", sa.Boolean, nullable=False),
    sa.Column("seed", sa.Integer, nullable=False),
    sa.Column("created_offset_seconds", sa.Integer, nullable=False),
)

app_reports = sa.Table(
    "synth_app_reports",
    metadata,
    sa.Column("report_id", sa.String(32), primary_key=True),
    sa.Column("call_id", sa.String(32), sa.ForeignKey("synth_calls.call_id"), nullable=False),
    sa.Column("scenario", sa.String(40), nullable=False),
    sa.Column("label", sa.String(20), nullable=False),
    sa.Column("wave_id", sa.String(48)),
    sa.Column("submitted_offset_seconds", sa.Integer, nullable=False),
    sa.Column("is_synthetic", sa.Boolean, nullable=False),
    sa.Column("seed", sa.Integer, nullable=False),
)

ground_truth = sa.Table(
    "synth_ground_truth",
    metadata,
    sa.Column("item_id", sa.String(32), primary_key=True),
    sa.Column("item_type", sa.String(16), nullable=False),
    sa.Column("scenario", sa.String(40), nullable=False),
    sa.Column("label", sa.String(20), nullable=False),
    sa.Column("features", json_type, nullable=False),
    sa.Column("synthetic_voice", sa.Boolean, nullable=False),
    sa.Column("is_synthetic", sa.Boolean, nullable=False),
)

generation_runs = sa.Table(
    "synth_generation_runs",
    metadata,
    sa.Column("run_id", sa.String(80), primary_key=True),
    sa.Column("seed", sa.Integer, nullable=False),
    sa.Column("call_count", sa.Integer, nullable=False),
    sa.Column("report_count", sa.Integer, nullable=False),
    sa.Column("site_count", sa.Integer, nullable=False),
    sa.Column("is_synthetic", sa.Boolean, nullable=False),
)

INSERT_ORDER = (
    cell_sites,
    accounts,
    devices,
    calls,
    app_reports,
    ground_truth,
    generation_runs,
)
