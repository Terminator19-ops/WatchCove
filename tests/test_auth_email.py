import logging
import subprocess
import sys

import pytest

from backend.auth_email import AuthEmail, DevelopmentEmailProvider, deliver_email, get_email_provider
from tests.test_config import make_settings


def test_development_link_reaches_uvicorn_terminal():
    result = subprocess.run([sys.executable, "-c", """
import logging.config
from uvicorn.config import LOGGING_CONFIG
logging.config.dictConfig(LOGGING_CONFIG)
from backend.auth_email import AuthEmail, get_email_provider
from tests.test_config import make_settings
get_email_provider(make_settings(environment='development')).send(
    AuthEmail('email_verification', 'test@example.org', 'http://localhost/verify-email#token=test-only'))
"""], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0
    assert "[DEVELOPMENT EMAIL]" in result.stderr
    assert "#token=test-only" in result.stderr


@pytest.fixture
def message():
    return AuthEmail("email_verification", "member@example.org", "https://app.example.org/verify-email#token=test-only")


def test_development_provider_logs_only_in_development(message, caplog):
    provider = get_email_provider(make_settings(environment="development"))
    with caplog.at_level(logging.WARNING):
        provider.send(message)
    assert "DEVELOPMENT EMAIL" in caplog.text
    assert message.link in caplog.text
    assert message.link not in repr(message)


def test_production_cannot_select_development_provider(message, caplog):
    settings = make_settings(environment="production", email_provider="development")
    with pytest.raises(RuntimeError):
        get_email_provider(settings)
    with pytest.raises(RuntimeError):
        DevelopmentEmailProvider(settings).send(message)
    assert message.link not in caplog.text


def test_production_requires_explicit_provider():
    with pytest.raises(RuntimeError):
        get_email_provider(make_settings(environment="production"))


@pytest.mark.parametrize("security", ["starttls", "ssl"])
def test_smtp_provider_uses_tls_and_never_logs_links(monkeypatch, message, caplog, security):
    sent = []
    operations = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            assert kwargs["timeout"] == 10
            if security == "ssl":
                assert kwargs["context"].check_hostname

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def starttls(self, *, context):
            assert context.check_hostname
            operations.append("tls")

        def login(self, *args):
            operations.append("login")

        def send_message(self, email):
            operations.append("send")
            sent.append(email)

    monkeypatch.setattr("backend.auth_email.smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("backend.auth_email.smtplib.SMTP_SSL", FakeSMTP)
    settings = make_settings(environment="production", email_provider="smtp",
                             auth_public_url="https://app.example.org", smtp_host="smtp.example.org",
                             smtp_security=security, smtp_username="test", smtp_password="test-only",
                             email_from="noreply@example.org")
    with caplog.at_level(logging.DEBUG):
        get_email_provider(settings).send(message)
    assert len(sent) == 1
    assert message.link in sent[0].get_content()
    assert operations == (["tls", "login", "send"] if security == "starttls" else ["login", "send"])
    assert message.link not in caplog.text


def test_delivery_failure_hides_provider_exception(message, caplog):
    class FailingProvider:
        def send(self, email):
            raise RuntimeError(email.link)

    deliver_email(FailingProvider(), message)
    assert "Authentication email delivery failed" in caplog.text
    assert message.link not in caplog.text


def test_smtp_requires_https_public_link():
    with pytest.raises(RuntimeError):
        get_email_provider(make_settings(environment="production", email_provider="smtp",
                                        smtp_host="smtp.example.org", email_from="noreply@example.org"))
