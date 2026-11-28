"""Store OSM names with H3 place profiles for local gazetteer lookups."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_place_profile_names"
down_revision = "0005_behaviour_evidence"
branch_labels = None
depends_on = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    op.add_column(
        "place_profiles",
        sa.Column(
            "osm_names",
            json_type,
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )


def downgrade():
    op.drop_column("place_profiles", "osm_names")
