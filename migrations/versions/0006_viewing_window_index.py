"""Index rolling usage by account and interval end."""
from alembic import op

revision = "0006_viewing_window_index"
down_revision = "0005_viewing_allowance"
branch_labels = depends_on = None


def upgrade():
    op.create_index("ix_viewing_user_end", "viewing_intervals", ["user_id", "ended_at"])


def downgrade():
    op.drop_index("ix_viewing_user_end", table_name="viewing_intervals")
