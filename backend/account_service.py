"""Account management operations reuse the account-first session lock."""
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from backend.auth_email import AuthEmail
from backend.auth_flows import AuthFlows
from backend.auth_sessions import SessionService, secret_digest
from backend.models import AccountToken, SecurityEvent, User
from backend.passwords import hash_password, verify_password


class AccountService(AuthFlows):
    def authenticated(self, cookie, csrf=None, mutation=False):
        return SessionService(self.db, clock=self.clock).resolve(cookie, csrf_token=csrf, require_csrf=mutation)

    def confirm(self, user, password):
        return verify_password(password, user.password_hash)

    def invalidate_credentials(self, user, event):
        now = self.clock()
        self.db.execute(update(AccountToken).where(AccountToken.user_id == user.id,
                        AccountToken.consumed_at.is_(None)).values(consumed_at=now))
        SessionService(self.db, clock=self.clock).revoke_all(user.id)
        self.db.add(SecurityEvent(user_id=user.id, kind=event, created_at=now))

    def change_password(self, user, password):
        user.password_hash = hash_password(password)
        self.invalidate_credentials(user, "password_change")

    def request_email(self, user, email):
        if self.db.scalar(select(User.id).where(User.email == email)) is not None:
            return None
        now = self.clock()
        self._consume_tokens(user, "email_change", now)
        secret = secrets.token_urlsafe(32)
        self.db.add(AccountToken(user_id=user.id, purpose="email_change", target_email=email,
                                token_hash=secret_digest(secret), created_at=now,
                                expires_at=now + timedelta(hours=24)))
        return AuthEmail("email_change", email, f"{self.public_url}/change-email#token={secret}")

    def verify_email_change(self, secret):
        result = self._token_account(secret, "email_change")
        if result is None:
            return False
        user, token = result
        if not token.target_email:
            return False
        try:
            with self.db.begin_nested():
                user.email = token.target_email
                self.db.flush()
        except IntegrityError as exc:
            if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) != "uq_users_email":
                raise
            return False
        user.email_verified_at = self.clock()
        self.invalidate_credentials(user, "email_change")
        return True

    def request_deletion(self, user):
        now = self.clock()
        user.status = "pending_deletion"
        user.deletion_requested_at = now
        user.deletion_deadline = now + timedelta(days=30)
        self.invalidate_credentials(user, "deletion_request")
