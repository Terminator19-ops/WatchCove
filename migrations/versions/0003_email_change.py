"""Support verification of a proposed account email."""
from alembic import op
import sqlalchemy as sa

revision = "0003_email_change"
down_revision = "0002_accounts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("account_tokens", sa.Column("target_email", sa.String(320), nullable=True))
    op.drop_constraint("ck_account_tokens_1", "account_tokens")
    op.drop_constraint("ck_token_lifetime", "account_tokens")
    op.create_check_constraint("ck_account_tokens_1", "account_tokens", "purpose IN ('email_verification','password_reset','email_change')")
    op.create_check_constraint("ck_token_lifetime", "account_tokens", "expires_at = created_at + CASE purpose WHEN 'password_reset' THEN interval '15 minutes' ELSE interval '24 hours' END")


def downgrade():
    op.execute("DELETE FROM account_tokens WHERE purpose = 'email_change'")
    op.drop_constraint("ck_account_tokens_1", "account_tokens")
    op.drop_constraint("ck_token_lifetime", "account_tokens")
    op.create_check_constraint("ck_account_tokens_1", "account_tokens", "purpose IN ('email_verification','password_reset')")
    op.create_check_constraint("ck_token_lifetime", "account_tokens", "expires_at = created_at + CASE purpose WHEN 'email_verification' THEN interval '24 hours' ELSE interval '15 minutes' END")
    op.drop_column("account_tokens", "target_email")
