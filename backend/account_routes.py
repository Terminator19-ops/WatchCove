"""Authenticated account endpoints with transaction-scoped session revalidation."""
import ipaddress
from contextlib import contextmanager
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import SecretStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend import auth_routes
from backend.account_service import AccountService
from backend.auth_email import EmailProvider, deliver_email
from backend.auth_http import clear_session_cookie, set_session_cookie
from backend.auth_routes import AuthInput, AuthRoute, EmailInput, LoginInput, TokenInput, AcceptedResponse, AccountResponse, LoginResponse, email_provider
from backend.auth_sessions import SessionService
from backend.auth_throttle import LoginThrottle
from backend.identity import normalize_username
from backend.models import AccountSession, Plan, SecurityEvent, User
from backend.passwords import verify_password

router = APIRouter(prefix="/account", tags=["account"], route_class=AuthRoute)


@contextmanager
def account_transaction(request):
    settings = auth_routes.get_settings()
    with auth_routes.get_session_factory()() as db:
        service = AccountService(db, settings.auth_public_url)
        authenticated = service.authenticated(request.cookies.get(settings.auth_cookie_name),
            request.headers.get("X-CSRF-Token"), request.method not in {"GET", "HEAD", "OPTIONS"})
        if authenticated is None:
            db.commit()
            raise HTTPException(401, "Authentication required")
        try:
            yield service, authenticated
            db.commit()
        except Exception:
            db.rollback()
            raise


class UsernameInput(AuthInput):
    username: str

    @field_validator("username")
    @classmethod
    def canonical_username(cls, value):
        return normalize_username(value)


class Confirmation(AuthInput):
    current_password: SecretStr


class PasswordInput(Confirmation):
    password: SecretStr = Field(min_length=12)


class EmailChangeInput(EmailInput):
    current_password: SecretStr


class DeletionInput(Confirmation):
    confirm: Literal[True]


def confirmed(service, user, body):
    if not service.confirm(user, body.current_password.get_secret_value()):
        raise HTTPException(401, "Authentication required")


def cleared():
    response = Response(status_code=204)
    clear_session_cookie(response, auth_routes.get_settings())
    return response


@router.get("")
def profile(request: Request):
    with account_transaction(request) as (service, auth):
        policy = service.db.get(Plan, auth.user.plan_name)
        return {**AccountResponse.from_user(auth.user).model_dump(), "status": auth.user.status,
                "session_policy": {"max_sessions": policy.max_sessions, "idle_seconds": policy.idle_seconds,
                                   "absolute_seconds": policy.absolute_seconds},
                "storage_quota": {"limit_bytes": policy.quota_bytes}}


@router.patch("/username", status_code=204)
def username(body: UsernameInput, request: Request):
    try:
        with account_transaction(request) as (service, auth):
            auth.user.username = body.username
            service.db.flush()
    except IntegrityError as exc:
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) != "uq_users_username":
            raise
        raise HTTPException(409, "Username unavailable") from None
    return Response(status_code=204)


@router.post("/password", status_code=204)
def password(body: PasswordInput, request: Request):
    with account_transaction(request) as (service, auth):
        confirmed(service, auth.user, body)
        service.change_password(auth.user, body.password.get_secret_value())
    return cleared()


@router.post("/email", status_code=202, response_model=AcceptedResponse)
def email(body: EmailChangeInput, request: Request, background: BackgroundTasks,
          provider: EmailProvider = Depends(email_provider)):
    with account_transaction(request) as (service, auth):
        confirmed(service, auth.user, body)
        message = service.request_email(auth.user, body.email)
    if message:
        background.add_task(deliver_email, provider, message)
    return AcceptedResponse()


@router.post("/email/verify", status_code=204)
def verify_email(body: TokenInput):
    with auth_routes.get_session_factory()() as db, db.begin():
        success = AccountService(db, auth_routes.get_settings().auth_public_url).verify_email_change(body.token.get_secret_value())
    if not success:
        raise HTTPException(400, "Invalid or expired token")
    return cleared()


@router.get("/sessions")
def sessions(request: Request):
    with account_transaction(request) as (service, auth):
        rows = service.db.scalars(select(AccountSession).where(AccountSession.user_id == auth.user.id)
                                  .order_by(AccountSession.created_at.desc())).all()
        return [{"id": row.id.hex, "current": row.id == auth.session.id, "device_label": row.device_label,
                 "created_at": row.created_at, "last_activity_at": row.last_activity_at,
                 "idle_expires_at": row.idle_expires_at, "absolute_expires_at": row.absolute_expires_at,
                 "revoked_at": row.revoked_at} for row in rows]


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(session_id: UUID, request: Request):
    with account_transaction(request) as (service, auth):
        row = service.db.get(AccountSession, session_id)
        if row is None or row.user_id != auth.user.id:
            raise HTTPException(404, "Session unavailable")
        SessionService(service.db).revoke(auth.user.id, session_id)
        current = session_id == auth.session.id
    return cleared() if current else Response(status_code=204)


@router.post("/sessions/logout-all", status_code=204)
def logout_all(request: Request):
    with account_transaction(request) as (service, auth):
        SessionService(service.db).revoke_all(auth.user.id)
    return cleared()


@router.post("/deletion", status_code=204)
def deletion(body: DeletionInput, request: Request):
    with account_transaction(request) as (service, auth):
        confirmed(service, auth.user, body)
        service.request_deletion(auth.user)
    return cleared()


@router.post("/recovery", response_model=LoginResponse)
def recovery(body: LoginInput, request: Request, response: Response):
    settings = auth_routes.get_settings()
    if settings.auth_throttle_key is None or len(settings.auth_throttle_key.get_secret_value().encode()) < 32:
        raise HTTPException(503, "Authentication is unavailable")
    try:
        address = str(ipaddress.ip_address(request.client.host if request.client else ""))
    except ValueError:
        raise HTTPException(401, "Authentication required") from None
    issued = None
    with auth_routes.get_session_factory()() as db, db.begin():
        service = AccountService(db, settings.auth_public_url)
        throttle = LoginThrottle(db, settings.auth_throttle_key.get_secret_value().encode())
        if throttle.allowed(body.email, address):
            user = db.scalar(select(User).where(User.email == body.email).with_for_update()
                             .execution_options(populate_existing=True))
            valid = verify_password(body.password.get_secret_value(), user.password_hash if user else None)
            if (valid and user and user.email_verified_at and user.status == "pending_deletion"
                    and user.deletion_deadline and service.clock() < user.deletion_deadline):
                user.status = "active"
                user.deletion_deadline = None
                user.deletion_requested_at = None
                service.invalidate_credentials(user, "recovery")
                throttle.succeeded(body.email, address, user_id=user.id)
                issued = SessionService(db).issue(user.id)
                account = AccountResponse.from_user(user)
            else:
                throttle.failed(body.email, address, user_id=user.id if user else None)
    if issued is None:
        raise HTTPException(401, "Authentication required")
    set_session_cookie(response, issued, settings)
    return LoginResponse(user=account, csrf_token=issued.csrf_token)
