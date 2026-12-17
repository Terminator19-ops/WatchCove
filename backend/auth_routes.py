"""Small HTTP handlers around the transactional authentication services."""

import ipaddress
from urllib.parse import urlsplit

from email_validator import validate_email
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from backend.auth_email import EmailProvider, deliver_email, get_email_provider
from backend.auth_flows import AuthFlows
from backend.auth_http import clear_session_cookie, get_authenticated_session, get_current_user, set_session_cookie
from backend.auth_sessions import AuthenticatedSession, SessionService, parse_session_cookie
from backend.auth_throttle import authenticate_password
from backend.config import get_settings
from backend.db import get_session_factory
from backend.identity import normalize_email, normalize_username
from backend.models import AccountSession, SecurityEvent, User


class AuthRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request: Request) -> Response:
            try:
                if request.method not in {"GET", "HEAD", "OPTIONS"}:
                    url = urlsplit(get_settings().auth_public_url)
                    allowed_origin = f"{url.scheme}://{url.netloc}"
                    origin = request.headers.get("origin")
                    if (origin is not None and origin != allowed_origin
                            or request.headers.get("sec-fetch-site") == "cross-site"):
                        raise HTTPException(403, "Request origin not allowed")
                response = await handler(request)
            except RequestValidationError:
                # FastAPI's default validation response includes rejected input.
                raise HTTPException(422, "Invalid authentication request",
                                    headers={"Cache-Control": "no-store"}) from None
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
                raise
            response.headers["Cache-Control"] = "no-store"
            return response

        return safe_handler


router = APIRouter(prefix="/auth", tags=["authentication"], route_class=AuthRoute)


class AuthInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class EmailInput(AuthInput):
    email: str = Field(max_length=320)

    @field_validator("email")
    @classmethod
    def canonical_email(cls, value: str) -> str:
        value = normalize_email(value)
        validate_email(value, check_deliverability=False)
        return value


class RegistrationInput(EmailInput):
    username: str
    password: SecretStr = Field(min_length=12)

    @field_validator("username")
    @classmethod
    def canonical_username(cls, value: str) -> str:
        return normalize_username(value)


class TokenInput(AuthInput):
    token: SecretStr = Field(min_length=1, max_length=256)


class LoginInput(EmailInput):
    password: SecretStr


class PasswordResetInput(TokenInput):
    password: SecretStr = Field(min_length=12)


class AccountResponse(BaseModel):
    id: str
    email: str
    username: str
    plan: str
    email_verified: bool

    @classmethod
    def from_user(cls, user: User) -> "AccountResponse":
        return cls(id=user.id.hex, email=user.email, username=user.username,
                   plan=user.plan_name, email_verified=user.email_verified_at is not None)


class LoginResponse(BaseModel):
    user: AccountResponse
    csrf_token: str


class AcceptedResponse(BaseModel):
    detail: str = "If the request is eligible, instructions will be sent by email."


def email_provider() -> EmailProvider:
    try:
        return get_email_provider(get_settings())
    except RuntimeError:
        raise HTTPException(503, "Authentication email is unavailable") from None


@router.post("/register", status_code=202, response_model=AcceptedResponse)
def register(
    body: RegistrationInput, background: BackgroundTasks,
    provider: EmailProvider = Depends(email_provider),
) -> AcceptedResponse:
    allowed = {normalize_email(email.strip()) for email in
               get_settings().registration_allowed_emails.split(",") if email.strip()}
    if allowed and body.email not in allowed:
        return AcceptedResponse()
    with get_session_factory()() as db, db.begin():
        message = AuthFlows(db, get_settings().auth_public_url).register(
            body.email, body.username, body.password.get_secret_value(),
        )
    if message is not None:
        background.add_task(deliver_email, provider, message)
    return AcceptedResponse()


@router.post("/verify-email", status_code=204)
def verify_email(body: TokenInput) -> Response:
    with get_session_factory()() as db, db.begin():
        verified = AuthFlows(db, get_settings().auth_public_url).verify_email(body.token.get_secret_value())
    if not verified:
        raise HTTPException(400, "Invalid or expired token")
    return Response(status_code=204)


@router.post("/resend-verification", status_code=202, response_model=AcceptedResponse)
def resend_verification(
    body: EmailInput, background: BackgroundTasks,
    provider: EmailProvider = Depends(email_provider),
) -> AcceptedResponse:
    with get_session_factory()() as db, db.begin():
        message = AuthFlows(db, get_settings().auth_public_url).resend_verification(body.email)
    if message is not None:
        background.add_task(deliver_email, provider, message)
    return AcceptedResponse()


@router.post("/login", response_model=LoginResponse)
def login(body: LoginInput, request: Request, response: Response) -> LoginResponse:
    settings = get_settings()
    try:
        client_ip = str(ipaddress.ip_address(request.client.host if request.client else ""))
    except ValueError:
        raise HTTPException(401, "Authentication required") from None
    with get_session_factory()() as db, db.begin():
        try:
            user = authenticate_password(db, body.email, body.password.get_secret_value(), client_ip, settings)
        except RuntimeError:
            raise HTTPException(503, "Authentication is unavailable") from None
        sessions = SessionService(db)
        if user is not None:
            cookie = request.cookies.get(settings.auth_cookie_name)
            parsed = parse_session_cookie(cookie)
            previous = db.get(AccountSession, parsed[0]) if parsed else None
            # Only resolve the account already locked by credential checking;
            # taking a second account lock would introduce a lock-order race.
            if previous is not None and previous.user_id == user.id:
                authenticated = sessions.resolve(cookie)
                if authenticated is not None:
                    sessions.revoke(user.id, authenticated.session.id)
        issued = sessions.issue(user.id) if user is not None else None
        account = AccountResponse.from_user(user) if issued is not None else None
    # Failed attempts must commit before an HTTP error is raised.
    if issued is None:
        raise HTTPException(401, "Authentication required")
    set_session_cookie(response, issued, settings)
    return LoginResponse(user=account, csrf_token=issued.csrf_token)


@router.post("/logout", status_code=204)
def logout(authenticated: AuthenticatedSession = Depends(get_authenticated_session)) -> Response:
    with get_session_factory()() as db, db.begin():
        SessionService(db).revoke(authenticated.user.id, authenticated.session.id)
        db.add(SecurityEvent(user_id=authenticated.user.id, kind="logout"))
    response = Response(status_code=204)
    clear_session_cookie(response, get_settings())
    return response


@router.get("/me", response_model=AccountResponse)
def current_user(user: User = Depends(get_current_user)) -> AccountResponse:
    return AccountResponse.from_user(user)


@router.post("/password-reset/request", status_code=202, response_model=AcceptedResponse)
def request_password_reset(
    body: EmailInput, background: BackgroundTasks,
    provider: EmailProvider = Depends(email_provider),
) -> AcceptedResponse:
    with get_session_factory()() as db, db.begin():
        message = AuthFlows(db, get_settings().auth_public_url).request_password_reset(body.email)
    if message is not None:
        background.add_task(deliver_email, provider, message)
    return AcceptedResponse()


@router.post("/password-reset/complete", status_code=204)
def complete_password_reset(body: PasswordResetInput) -> Response:
    with get_session_factory()() as db, db.begin():
        reset = AuthFlows(db, get_settings().auth_public_url).reset_password(
            body.token.get_secret_value(), body.password.get_secret_value(),
        )
    if not reset:
        raise HTTPException(400, "Invalid or expired token")
    response = Response(status_code=204)
    clear_session_cookie(response, get_settings())
    return response
