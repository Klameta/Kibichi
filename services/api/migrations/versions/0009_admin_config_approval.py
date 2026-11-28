"""Track configuration review and activation metadata."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009_admin_config_approval"
down_revision = "0008_audit_packs"
branch_labels = None
depends_on = None
json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    op.add_column(
        "config_versions",
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="active",
        ),
    )
    op.add_column("config_versions", sa.Column("submitted_by", sa.String(length=128)))
    op.add_column("config_versions", sa.Column("approved_by", sa.String(length=128)))
    op.add_column(
        "config_versions",
        sa.Column("approved_at", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "config_versions",
        sa.Column("previous_version", sa.String(length=80)),
    )
    op.add_column(
        "config_versions",
        sa.Column("evaluation_metrics", json_type),
    )
    op.create_index(
        "ix_config_versions_status_created",
        "config_versions",
        ["config_name", "status", "created_at"],
    )
    op.create_index(
        "uq_config_versions_one_pending_scoring",
        "config_versions",
        ["config_name"],
        unique=True,
        postgresql_where=sa.text(
            "config_name = 'scoring' AND status = 'pending_approval'"
        ),
        sqlite_where=sa.text(
            "config_name = 'scoring' AND status = 'pending_approval'"
        ),
    )


def downgrade():
    op.drop_index(
        "uq_config_versions_one_pending_scoring",
        table_name="config_versions",
    )
    op.drop_index("ix_config_versions_status_created", table_name="config_versions")
    op.drop_column("config_versions", "evaluation_metrics")
    op.drop_column("config_versions", "previous_version")
    op.drop_column("config_versions", "approved_at")
    op.drop_column("config_versions", "approved_by")
    op.drop_column("config_versions", "submitted_by")
    op.drop_column("config_versions", "status")
