"""Cookie transport and reusable authentication/CSRF dependencies."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from backend.auth_sessions import AuthenticatedSession, IssuedSession, SessionService
from backend.config import Settings, get_settings
from backend.db import get_session_factory
from backend.models import User

router = APIRouter(prefix="/auth", tags=["authentication"])
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def set_session_cookie(response: Response, issued: IssuedSession, settings: Settings) -> None:
    """Call only after the transaction issuing the session has committed."""
    remaining = max(0, int((issued.absolute_expires_at - datetime.now(UTC)).total_seconds()))
    response.set_cookie(
        key=settings.auth_cookie_name, value=issued.cookie_value,
        max_age=remaining, expires=issued.absolute_expires_at,
        path=settings.auth_cookie_path, domain=settings.auth_cookie_domain,
        secure=settings.secure_auth_cookie, httponly=True, samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.auth_cookie_name, path=settings.auth_cookie_path,
        domain=settings.auth_cookie_domain, secure=settings.secure_auth_cookie,
        httponly=True, samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"


def get_authenticated_session(request: Request) -> AuthenticatedSession:
    settings = get_settings()
    with get_session_factory()() as db:
        authenticated = SessionService(db).resolve(
            request.cookies.get(settings.auth_cookie_name),
            csrf_token=request.headers.get("X-CSRF-Token"),
            require_csrf=request.method not in SAFE_METHODS,
        )
        # Commit expiry bookkeeping even when authentication is rejected.
        db.commit()
        if authenticated is None:
            raise HTTPException(
                status_code=401, detail="Authentication required", headers={"Cache-Control": "no-store"},
            )
        return authenticated


def get_current_user(authenticated: AuthenticatedSession = Depends(get_authenticated_session)) -> User:
    """Return an internal account object. Routes must use explicit response schemas."""
    return authenticated.user


class CsrfResponse(BaseModel):
    csrf_token: str


@router.get("/csrf", response_model=CsrfResponse)
def get_csrf_token(
    response: Response, authenticated: AuthenticatedSession = Depends(get_authenticated_session),
) -> CsrfResponse:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Cookie"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return CsrfResponse(csrf_token=authenticated.csrf_token)
