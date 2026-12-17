"""Rolling viewing allowance and persistent playback leases."""
import sqlalchemy as sa
from alembic import op

revision = "0005_viewing_allowance"
down_revision = "0004_media_title"
branch_labels = depends_on = None


def upgrade():
    op.add_column("plans", sa.Column("viewing_seconds", sa.Integer(), server_default="600", nullable=False))
    op.add_column("users", sa.Column("viewing_seconds_override", sa.Integer(), nullable=True))
    op.create_check_constraint("ck_plan_viewing", "plans", "viewing_seconds >= 0")
    op.create_check_constraint("ck_user_viewing", "users", "viewing_seconds_override >= 0")
    op.execute("UPDATE plans SET idle_seconds = 604800, absolute_seconds = 2592000 WHERE name IN ('free','pro')")
    op.create_table("playback_leases",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("media_id", sa.Uuid(), sa.ForeignKey("media.id", ondelete="CASCADE"), nullable=False),
        sa.Column("last_report_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("playing", sa.Boolean(), nullable=False))
    op.create_table("viewing_intervals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ended_at >= started_at", name="ck_viewing_interval"))
    op.create_index("ix_viewing_intervals_user_id", "viewing_intervals", ["user_id"])


def downgrade():
    op.drop_table("viewing_intervals")
    op.drop_table("playback_leases")
    op.drop_constraint("ck_user_viewing", "users")
    op.drop_constraint("ck_plan_viewing", "plans")
    op.drop_column("users", "viewing_seconds_override")
    op.drop_column("plans", "viewing_seconds")
