"""Store H3-indexed OSM and population profiles."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004_place_profiles"
down_revision = "0003_scoring_config_versions"
branch_labels = None
depends_on = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    op.create_table(
        "place_profiles",
        sa.Column("h3_index", sa.String(length=15), primary_key=True),
        sa.Column("building_types", json_type, nullable=False),
        sa.Column("land_use", json_type, nullable=False),
        sa.Column("population_density", sa.Float(), nullable=True),
        sa.Column(
            "population_samples",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "osm_feature_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "osm_covered",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )


def downgrade():
    op.drop_table("place_profiles")
