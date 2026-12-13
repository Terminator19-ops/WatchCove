"""accounts

Revision ID: 0002_accounts
Revises: 0001_initial
Create Date: 2026-12-13 13:21:52.750905

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa



revision: str = '0002_accounts'
down_revision: Union[str, Sequence[str], None] = '0001_initial'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('auth_throttles',
    sa.Column('pair_hash', sa.LargeBinary(), nullable=False),
    sa.Column('failed_attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_failure_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('blocked_until', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint('octet_length(pair_hash) = 32 AND failed_attempts >= 0', name='ck_auth_throttles_1'),
    sa.PrimaryKeyConstraint('pair_hash')
    )
    op.create_table('plans',
    sa.Column('name', sa.String(length=32), nullable=False),
    sa.Column('max_sessions', sa.Integer(), nullable=False),
    sa.Column('idle_seconds', sa.Integer(), nullable=False),
    sa.Column('absolute_seconds', sa.Integer(), nullable=False),
    sa.Column('quota_bytes', sa.BigInteger(), nullable=False),
    sa.CheckConstraint('max_sessions > 0 AND idle_seconds > 0 AND absolute_seconds >= idle_seconds AND quota_bytes >= 0', name='ck_plan_limits'),
    sa.PrimaryKeyConstraint('name')
    )
    op.create_table('account_sessions',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('secret_hash', sa.LargeBinary(), nullable=False),
    sa.Column('csrf_hash', sa.LargeBinary(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_activity_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('idle_expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('absolute_expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revocation_reason', sa.String(length=128), nullable=True),
    sa.Column('device_label', sa.String(length=128), nullable=True),
    sa.CheckConstraint('octet_length(secret_hash) = 32 AND octet_length(csrf_hash) = 32', name='ck_account_sessions_1'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_account_sessions_user_id'), 'account_sessions', ['user_id'], unique=False)
    op.create_table('account_tokens',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('purpose', sa.String(length=128), nullable=False),
    sa.Column('token_hash', sa.LargeBinary(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("purpose IN ('email_verification','password_reset')", name='ck_account_tokens_1'),
    sa.CheckConstraint("expires_at = created_at + CASE purpose WHEN 'email_verification' THEN interval '24 hours' ELSE interval '15 minutes' END", name="ck_token_lifetime"),
    sa.CheckConstraint('octet_length(token_hash) = 32', name='ck_account_tokens_2'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('token_hash')
    )
    op.create_index(op.f('ix_account_tokens_user_id'), 'account_tokens', ['user_id'], unique=False)
    op.create_table('security_events',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('kind', sa.String(length=128), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('registration','login_success','login_failure','logout','password_change','password_reset','email_change','session_revocation','deletion_request','recovery')", name='ck_security_events_1'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_security_events_user_id'), 'security_events', ['user_id'], unique=False)
    op.add_column('users', sa.Column('email', sa.String(length=320), nullable=True))
    op.add_column('users', sa.Column('password_hash', sa.String(length=512), nullable=True))
    op.add_column('users', sa.Column('status', sa.String(length=20), server_default='active', nullable=False))
    op.add_column('users', sa.Column('plan_name', sa.String(length=32), server_default='free', nullable=False))
    op.add_column('users', sa.Column('email_verified_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('last_session_ended_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('deletion_requested_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('deletion_deadline', sa.DateTime(timezone=True), nullable=True))
    op.execute("INSERT INTO plans VALUES ('free', 1, 300, 600, 5368709120), ('pro', 5, 1800, 86400, 53687091200)")
    op.execute("UPDATE users SET email = id::text || '@watchcove.invalid', username = lower(btrim(username))")
    op.alter_column("users", "email", nullable=False)
    op.create_check_constraint("ck_users_identity", "users", "email = lower(btrim(email)) AND username = lower(btrim(username)) AND email <> '' AND username <> ''")
    op.create_check_constraint("ck_users_status", "users", "status IN ('active','inactive','pending_deletion')")
    op.create_check_constraint("ck_users_password_hash", "users", "password_hash LIKE '$argon2id$%'")
    op.create_unique_constraint('uq_users_email', 'users', ['email'])
    op.create_foreign_key('fk_users_plan', 'users', 'plans', ['plan_name'], ['name'])


def downgrade() -> None:
    op.drop_constraint('fk_users_plan', 'users', type_='foreignkey')
    op.drop_constraint('uq_users_email', 'users', type_='unique')
    op.drop_constraint("ck_users_identity", "users")
    op.drop_constraint("ck_users_status", "users")
    op.drop_constraint("ck_users_password_hash", "users")
    op.drop_column('users', 'deletion_deadline')
    op.drop_column('users', 'deletion_requested_at')
    op.drop_column('users', 'last_session_ended_at')
    op.drop_column('users', 'email_verified_at')
    op.drop_column('users', 'plan_name')
    op.drop_column('users', 'status')
    op.drop_column('users', 'password_hash')
    op.drop_column('users', 'email')
    op.drop_index(op.f('ix_security_events_user_id'), table_name='security_events')
    op.drop_table('security_events')
    op.drop_index(op.f('ix_account_tokens_user_id'), table_name='account_tokens')
    op.drop_table('account_tokens')
    op.drop_index(op.f('ix_account_sessions_user_id'), table_name='account_sessions')
    op.drop_table('account_sessions')
    op.drop_table('plans')
    op.drop_table('auth_throttles')
