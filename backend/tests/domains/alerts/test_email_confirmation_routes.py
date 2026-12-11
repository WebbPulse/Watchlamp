"""Saving an email sink mails confirmation links, and the public link pages confirm."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from app.domains.alerts.email_confirmations import (
    CONFIRMATION_PATH,
    ConfirmationMailer,
    EmailRecipientRepository,
    email_recipient_repository,
)
from app.domains.alerts.router import get_mailer
from app.wiring import build_app
from app.settings import get_settings, reset_settings_cache
from tests.domains.alerts.fakes import FakeEmailSender, FakeSendCap
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.alerts.ses import EmailMessage

A = auth_headers(ORG_A)
SINKS = "/v1/alert-sinks"
API = "https://api.watchlamp.dev"
ADDRESS = "oncall@example.com"


@pytest.fixture(autouse=True)
def master_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give the app an in-memory envelope master key.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        Nothing; the settings cache is reset on either side.
    """
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    yield
    reset_settings_cache()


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
def api(client: TestClient, recipients: EmailRecipientRepository, sender: FakeEmailSender) -> Iterator[TestClient]:
    """Return the client with confirmation mail going to the fake sender.

    Args:
        client: The test client.
        recipients: The confirmation repository.
        sender: The fake sender.

    Yields:
        The client.
    """
    app: Any = client.app
    app.dependency_overrides[get_mailer] = lambda: ConfirmationMailer(
        repository=recipients, sender=sender, from_address="alerts@watchlamp.dev", api_url=API, cap=FakeSendCap()
    )
    yield client
    app.dependency_overrides.pop(get_mailer, None)


def _create(api: TestClient, *, enabled: bool = True) -> dict[str, Any]:
    """Create an email sink to two recipients.

    Args:
        api: The test client.
        enabled: Whether the sink is enabled.

    Returns:
        The created sink.
    """
    body = {
        "name": "On-call",
        "type": "email",
        "enabled": enabled,
        "config": {"recipients": [ADDRESS, "ops@example.com"]},
    }
    response = api.post(SINKS, json=body, headers=A)
    assert response.status_code == 201, response.text
    return response.json()


def _link_path(message: EmailMessage) -> str:
    """Read the confirmation link's path out of a confirmation email.

    Args:
        message: The email.

    Returns:
        The path, starting at `/v1/email-confirmations/`.
    """
    link = next(line for line in message.text.splitlines() if line.startswith(f"{API}{CONFIRMATION_PATH}/"))
    return link.removeprefix(API)


def test_saving_an_email_sink_mails_each_recipient_a_confirmation(api: TestClient, sender: FakeEmailSender) -> None:
    """Each recipient gets one confirmation mail; a disabled sink mails nobody."""
    _create(api, enabled=False)
    assert sender.sent == []

    _create(api)

    assert sorted(message.recipients for message in sender.sent) == [(ADDRESS,), ("ops@example.com",)]


def test_updating_an_email_sink_mails_new_recipients(api: TestClient, sender: FakeEmailSender) -> None:
    """Adding a recipient on update mails only the newcomer within the cooldown."""
    created = _create(api)
    sender.sent.clear()

    response = api.patch(
        f"{SINKS}/{created['sink_id']}",
        json={"version": 1, "config": {"recipients": [ADDRESS, "ops@example.com", "new@example.com"]}},
        headers=A,
    )

    assert response.status_code == 200, response.text
    assert [message.recipients for message in sender.sent] == [("new@example.com",)]


def test_the_link_page_confirms_only_on_post(
    api: TestClient, sender: FakeEmailSender, recipients: EmailRecipientRepository
) -> None:
    """Opening the link changes nothing; pressing its button confirms the address."""
    _create(api)
    message = next(message for message in sender.sent if message.recipients == (ADDRESS,))
    path = _link_path(message)

    page = api.get(path)
    assert page.status_code == 200
    assert '<form method="post">' in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()

    confirmed = api.post(path)

    assert confirmed.status_code == 200
    assert ADDRESS in confirmed.text
    assert recipients.confirmed(ORG_A, [ADDRESS, "ops@example.com"]) == frozenset({ADDRESS})


@pytest.mark.parametrize("token", ["garbage", "b3JnLWEKb25jYWxsQGV4YW1wbGUuY29t.wrong-secret", "x" * 2000])
def test_a_bad_link_confirms_nothing(api: TestClient, recipients: EmailRecipientRepository, token: str) -> None:
    """A malformed, forged or oversized token answers 400 and confirms nobody."""
    _create(api)

    assert api.get(f"{CONFIRMATION_PATH}/{token}").status_code in {200, 400}
    response = api.post(f"{CONFIRMATION_PATH}/{token}")

    assert response.status_code == 400
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()


@pytest.mark.parametrize("method", ["get", "post"])
def test_the_link_pages_declare_the_invalid_link_answer(method: str) -> None:
    """Both link pages declare the 400 they answer for a bad link, so clients and the e2e suite expect it."""
    operation = build_app().openapi()["paths"][f"{CONFIRMATION_PATH}/{{token}}"][method]

    assert "400" in operation["responses"]
