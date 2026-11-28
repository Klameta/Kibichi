"""Store immutable versions of scoring configurations."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_scoring_config_versions"
down_revision = "0002_report_signals"
branch_labels = None
depends_on = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    op.create_table(
        "config_versions",
        sa.Column("config_name", sa.String(length=80), primary_key=True),
        sa.Column("version", sa.String(length=80), primary_key=True),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column("configuration", json_type, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )


def downgrade():
    op.drop_table("config_versions")
