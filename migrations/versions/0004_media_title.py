"""Add a changeable media title while retaining original filenames."""

from alembic import op
import sqlalchemy as sa

revision = "0004_media_title"
down_revision = "0003_email_change"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media", sa.Column("title", sa.String(255), nullable=True))
    op.execute("UPDATE media SET title = original_filename")


def downgrade():
    op.drop_column("media", "title")
