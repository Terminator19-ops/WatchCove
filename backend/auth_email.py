"""Provider-independent authentication email with a development-only link logger."""

import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Literal, Protocol

from email_validator import EmailNotValidError, validate_email

from backend.config import Settings

logger = logging.getLogger(__name__)
development_logger = logging.getLogger("watchcove.development_email")


@dataclass(frozen=True)
class AuthEmail:
    purpose: Literal["email_verification", "password_reset", "email_change"]
    recipient: str = field(repr=False)
    link: str = field(repr=False)


class EmailProvider(Protocol):
    def send(self, message: AuthEmail) -> None: ...


class DevelopmentEmailProvider:
    def __init__(self, settings: Settings):
        self.settings = settings

    def send(self, message: AuthEmail) -> None:
        if self.settings.environment not in {"development", "test"}:
            raise RuntimeError("Development email is unavailable in production")
        development_logger.warning(
            "[DEVELOPMENT EMAIL] %s for %s: %s",
            message.purpose, message.recipient, message.link,
        )


class SmtpEmailProvider:
    def __init__(self, settings: Settings):
        self.settings = settings

    def send(self, message: AuthEmail) -> None:
        settings = self.settings
        if settings.environment != "production":
            raise RuntimeError("SMTP email is only enabled in production")
        email = EmailMessage()
        email["From"] = settings.email_from
        email["To"] = message.recipient
        email["Subject"] = (
            "Verify your WatchCove email" if message.purpose in {"email_verification", "email_change"}
            else "Reset your WatchCove password"
        )
        email.set_content(f"{email['Subject']}\n\n{message.link}\n\nIf you did not request this, you can ignore this email.")
        context = ssl.create_default_context()
        if settings.smtp_security == "ssl":
            connection = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10, context=context)
        else:
            connection = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
        with connection as smtp:
            if settings.smtp_security == "starttls":
                smtp.starttls(context=context)
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            smtp.send_message(email)


def get_email_provider(settings: Settings) -> EmailProvider:
    if settings.environment in {"development", "test"}:
        if settings.email_provider not in {None, "development"}:
            raise RuntimeError("Development environments require the development email provider")
        return DevelopmentEmailProvider(settings)
    if settings.email_provider != "smtp":
        raise RuntimeError("Configure a production email provider")
    if not settings.auth_public_url.startswith("https://") or not settings.smtp_host or not settings.email_from:
        raise RuntimeError("Configure HTTPS authentication links, SMTP host and sender")
    if bool(settings.smtp_username) != bool(settings.smtp_password):
        raise RuntimeError("Configure both SMTP username and password")
    try:
        validate_email(settings.email_from, check_deliverability=False)
    except EmailNotValidError:
        raise RuntimeError("Configure a valid email sender") from None
    return SmtpEmailProvider(settings)


def deliver_email(provider: EmailProvider, message: AuthEmail) -> None:
    """Run after commit. Resend/request endpoints recover from delivery failure."""
    try:
        provider.send(message)
    except Exception:
        # Provider exception messages can contain credentials, recipients or links.
        logger.error("Authentication email delivery failed")
