"""Neither logs nor trace spans record a confirmation token or the address it names."""

from __future__ import annotations

import io
import logging
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from webbpulse.logging import JsonFormatter

from app.domains.alerts.email_confirmations import (
    CONFIRMATION_PATH,
    ConfirmationMailer,
    EmailRecipientRepository,
    email_recipient_repository,
    issue_token,
    recipient_key,
)
from app.domains.alerts.registry import TransientDeliveryError
from app.domains.alerts.router import get_mailer
from app.settings import get_settings, reset_settings_cache
from app.wiring import build_app
from tests.domains.alerts.fakes import FakeEmailSender, FakeSendCap
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mypy_boto3_dynamodb.service_resource import Table

ADDRESS = "oncall@example.com"
SINKS = "/v1/alert-sinks"


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    """Record every span the app and its AWS calls start.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        The exporter holding the finished spans.
    """
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr("opentelemetry.trace._TRACER_PROVIDER", provider)
    instrumentor = BotocoreInstrumentor()
    instrumentor.instrument(tracer_provider=provider)
    yield exporter
    instrumentor.uninstrument()


@pytest.fixture
def logs() -> Iterator[io.StringIO]:
    """Capture what production's JSON formatter writes at INFO.

    Yields:
        The written lines.
    """
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    yield stream
    root.removeHandler(handler)
    root.setLevel(level)


@pytest.fixture
def recipients(table: Table) -> EmailRecipientRepository:
    """Return the confirmation repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    return email_recipient_repository(get_settings())


@pytest.fixture
def sender() -> FakeEmailSender:
    """Return a fake sender that records confirmation mail.

    Returns:
        The sender.
    """
    return FakeEmailSender()


@pytest.fixture
def api(
    spans: InMemorySpanExporter,
    recipients: EmailRecipientRepository,
    sender: FakeEmailSender,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    """Serve a traced app that answers a fault with its 500 instead of raising it.

    Args:
        spans: The exporter, installed before the app is built so its requests are traced.
        recipients: The confirmation repository.
        sender: The fake sender.
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        The client.
    """
    _ = spans
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    app = build_app()
    app.dependency_overrides[get_mailer] = lambda: ConfirmationMailer(
        repository=recipients,
        sender=sender,
        from_address="alerts@watchlamp.dev",
        api_url="https://api.watchlamp.dev",
        cap=FakeSendCap(),
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    reset_settings_cache()


def _create_sink(api: TestClient) -> None:
    """Save an email sink, which mails its recipient a confirmation.

    Args:
        api: The test client.
    """
    body: dict[str, Any] = {"name": "On-call", "type": "email", "config": {"recipients": [ADDRESS]}}
    response = api.post(SINKS, json=body, headers=auth_headers(ORG_A))
    assert response.status_code == 201, response.text


def _mailed_token(sender: FakeEmailSender) -> str:
    """Read the token out of the mailed link.

    Args:
        sender: The sender that recorded the mail.

    Returns:
        The token.
    """
    line = next(line for line in sender.sent[0].text.splitlines() if CONFIRMATION_PATH in line)
    return line.partition("#")[2]


def _assert_clean(logs: io.StringIO, spans: InMemorySpanExporter, token: str) -> None:
    """Assert the confirmation was logged and traced without its token or address.

    Args:
        logs: The captured log lines.
        spans: The captured spans.
        token: The token sent.
    """
    written = logs.getvalue()
    traced = "\n".join(span.to_json() for span in spans.get_finished_spans())
    assert f'"http_path":"{CONFIRMATION_PATH}"' in written
    assert CONFIRMATION_PATH in traced
    assert "DynamoDB" in traced
    subject, _, secret = token.partition(".")
    for private in (subject, secret, ADDRESS):
        assert private not in written
        assert private not in traced


def test_confirming_leaves_no_token_or_address_in_logs_or_spans(
    api: TestClient, sender: FakeEmailSender, logs: io.StringIO, spans: InMemorySpanExporter
) -> None:
    """Mailing, opening, confirming and reusing a link records neither secret nor address."""
    _create_sink(api)
    token = _mailed_token(sender)

    assert api.get(CONFIRMATION_PATH).status_code == 200
    assert api.post(CONFIRMATION_PATH, json={"token": token}).status_code == 200
    assert api.post(CONFIRMATION_PATH, json={"token": token}).status_code == 400
    assert api.post(CONFIRMATION_PATH, json={"token": [token]}).status_code == 422

    _assert_clean(logs, spans, token)


def test_a_fault_while_confirming_leaves_no_token_or_address_in_logs_or_spans(
    api: TestClient, table: Table, logs: io.StringIO, spans: InMemorySpanExporter
) -> None:
    """The traceback logged for an unreadable stored record holds none of its values."""
    token, _ = issue_token(ORG_A, ADDRESS)
    table.put_item(Item={**recipient_key(ORG_A, ADDRESS), "address": ADDRESS})

    assert api.post(CONFIRMATION_PATH, json={"token": token}).status_code == 500

    assert "ValidationError" in logs.getvalue()
    _assert_clean(logs, spans, token)


def test_a_failed_confirmation_mail_leaves_no_address_in_logs_or_spans(
    api: TestClient, sender: FakeEmailSender, logs: io.StringIO, spans: InMemorySpanExporter
) -> None:
    """A send the provider refuses is logged without naming the recipient."""
    sender.error = TransientDeliveryError("SES failed: Throttling")

    _create_sink(api)

    assert "email confirmation failed" in logs.getvalue()
    assert ADDRESS not in logs.getvalue()
    traced = [span.to_json() for span in spans.get_finished_spans()]
    assert any(SINKS in span for span in traced)
    assert any("DynamoDB" in span for span in traced)
    assert ADDRESS not in "\n".join(traced)
