"""Add persistent synthetic seed records and first-run marker."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_scaffold_seed_tables"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "seed_runs",
        sa.Column("seed_key", sa.String(length=120), primary_key=True),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_table(
        "seed_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("external_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
    )


def downgrade():
    op.drop_table("seed_records")
    op.drop_table("seed_runs")
