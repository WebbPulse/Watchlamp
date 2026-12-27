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
from app.domains.alerts.registry import TransientDeliveryError
from app.domains.alerts.router import get_mailer
from app.settings import get_settings, reset_settings_cache
from app.wiring import build_app
from tests.domains.alerts.fakes import WEBHOOK_SECRET, FakeEmailSender, FakeSendCap
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    import io
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from httpx2 import Response
    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.alerts.ses import EmailMessage

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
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
    _set_mailer(client, recipients, sender)
    yield client
    app.dependency_overrides.pop(get_mailer, None)


def _set_mailer(
    client: TestClient, recipients: EmailRecipientRepository, sender: FakeEmailSender, **changes: Any
) -> None:
    """Point the app's confirmation mail at a mailer with some parts changed.

    Args:
        client: The test client.
        recipients: The confirmation repository.
        sender: The fake sender.
        changes: Mailer fields to override.
    """
    parts: dict[str, Any] = {"from_address": "alerts@watchlamp.dev", "api_url": API, "cap": FakeSendCap(), **changes}
    app: Any = client.app
    app.dependency_overrides[get_mailer] = lambda: ConfirmationMailer(repository=recipients, sender=sender, **parts)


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


def _resend(api: TestClient, sink_id: str, address: str = ADDRESS, headers: dict[str, str] = A) -> Response:
    """Ask for a recipient's confirmation email again.

    Args:
        api: The test client.
        sink_id: The sink.
        address: The recipient.
        headers: The caller's credential.

    Returns:
        The response.
    """
    return api.post(f"{SINKS}/{sink_id}/recipients/resend", json={"address": address}, headers=headers)


def test_an_email_sink_reports_each_recipients_state(api: TestClient, sender: FakeEmailSender) -> None:
    """Create, read, list and update all say who confirmed and when each was last mailed."""
    created = _create(api)
    assert [(state["address"], state["status"]) for state in created["recipient_status"]] == [
        (ADDRESS, "pending"),
        ("ops@example.com", "pending"),
    ]
    assert all(state["last_sent_at"] for state in created["recipient_status"])

    message = next(message for message in sender.sent if message.recipients == (ADDRESS,))
    api.post(_link_path(message))

    path = f"{SINKS}/{created['sink_id']}"
    fetched = api.get(path, headers=A).json()
    listed = api.get(SINKS, headers=A).json()["items"][0]
    updated = api.patch(path, json={"version": 1, "name": "Renamed"}, headers=A).json()
    for sink in (fetched, listed, updated):
        assert [state["status"] for state in sink["recipient_status"]] == ["confirmed", "pending"]
        assert "token_hash" not in str(sink)


def test_a_recipient_never_mailed_is_pending(api: TestClient) -> None:
    """A disabled sink mails nobody, so its recipients are pending with no send time."""
    created = _create(api, enabled=False)

    assert created["recipient_status"][0] == {"address": ADDRESS, "status": "pending", "last_sent_at": None}


def test_other_sink_types_carry_no_recipient_status(api: TestClient) -> None:
    """Only email sinks answer the field, and only email sinks have recipients to resend to."""
    body = {"name": "Hook", "type": "standupless", "config": {"integration_key": WEBHOOK_SECRET}}
    response = api.post(SINKS, json=body, headers=A)
    assert response.status_code == 201, response.text

    assert "recipient_status" not in response.json()
    assert "recipient_status" not in api.get(SINKS, headers=A).json()["items"][0]
    assert _resend(api, response.json()["sink_id"]).status_code == 404


def test_confirmation_in_one_org_does_not_show_in_another(api: TestClient, sender: FakeEmailSender) -> None:
    """The same address confirmed for one org still reads as pending in another."""
    _create(api)
    api.post(_link_path(next(message for message in sender.sent if message.recipients == (ADDRESS,))))

    body = {"name": "Theirs", "type": "email", "config": {"recipients": [ADDRESS]}}
    theirs = api.post(SINKS, json=body, headers=B).json()

    assert [state["status"] for state in theirs["recipient_status"]] == ["pending"]


def test_resending_mails_a_pending_recipient_once_per_cooldown(api: TestClient, sender: FakeEmailSender) -> None:
    """A first send goes out; asking again within the cooldown answers 429 and mails nobody."""
    sink_id = _create(api, enabled=False)["sink_id"]

    sent = _resend(api, sink_id, address="oncall@EXAMPLE.com")
    again = _resend(api, sink_id)

    assert sent.status_code == 202, sent.text
    assert sent.json()["status"] == "pending"
    assert sent.json()["last_sent_at"]
    assert again.status_code == 429
    assert again.json()["error_code"] == "RESEND_COOLDOWN"
    assert 0 < int(again.headers["retry-after"]) <= 3600
    assert [message.recipients for message in sender.sent] == [(ADDRESS,)]


def test_a_confirmed_recipient_is_not_mailed_again(api: TestClient, sender: FakeEmailSender) -> None:
    """Resending to a recipient that confirmed answers 409."""
    sink_id = _create(api)["sink_id"]
    api.post(_link_path(next(message for message in sender.sent if message.recipients == (ADDRESS,))))
    sender.sent.clear()

    response = _resend(api, sink_id)

    assert response.status_code == 409
    assert response.json()["error_code"] == "RECIPIENT_ALREADY_CONFIRMED"
    assert sender.sent == []


def test_only_the_sinks_own_recipients_can_be_mailed(api: TestClient, sender: FakeEmailSender) -> None:
    """Another org's sink, an unknown sink and an address the sink does not name all answer 404."""
    sink_id = _create(api, enabled=False)["sink_id"]

    assert _resend(api, sink_id, headers=B).status_code == 404
    assert _resend(api, "01JB0000000000000000000ZZZ").status_code == 404
    assert _resend(api, sink_id, address="stranger@example.com").status_code == 404
    assert _resend(api, sink_id, address="not an address").status_code == 404
    assert sender.sent == []


@pytest.mark.parametrize(
    ("changes", "error", "status_code", "error_code"),
    [
        ({"cap": FakeSendCap(remaining=0)}, None, 429, "EMAIL_CAP_REACHED"),
        ({"from_address": ""}, None, 503, "EMAIL_UNAVAILABLE"),
        ({}, TransientDeliveryError("SES failed: Throttling"), 502, "EMAIL_SEND_FAILED"),
    ],
)
def test_a_resend_that_cannot_send_says_why(  # noqa: PLR0913
    api: TestClient,
    recipients: EmailRecipientRepository,
    sender: FakeEmailSender,
    *,
    changes: dict[str, Any],
    error: Exception | None,
    status_code: int,
    error_code: str,
) -> None:
    """A spent allowance, missing configuration and a provider failure are told apart."""
    sink_id = _create(api, enabled=False)["sink_id"]
    sender.error = error
    _set_mailer(api, recipients, sender, **changes)

    response = _resend(api, sink_id)

    assert response.status_code == status_code
    assert response.json()["error_code"] == error_code


def test_no_log_line_names_a_recipient(api: TestClient, sender: FakeEmailSender, service_logs: io.StringIO) -> None:
    """Reads, resends, refusals and provider failures log nothing that identifies the address."""
    sink_id = _create(api, enabled=False)["sink_id"]
    sender.error = TransientDeliveryError("SES failed: Throttling")
    _resend(api, sink_id)
    sender.error = None
    _resend(api, sink_id)
    _resend(api, sink_id)
    _resend(api, sink_id, address="stranger@example.com")
    api.get(SINKS, headers=A)

    logged = service_logs.getvalue()
    assert "email confirmation failed" in logged
    assert "oncall" not in logged
    assert "stranger" not in logged
