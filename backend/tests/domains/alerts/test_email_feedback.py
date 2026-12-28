"""SES bounces and complaints take an address off alert email in the org that sent to it."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from app import email_feedback_worker
from app.domains.alerts.email_confirmations import (
    EmailRecipientRepository,
    email_recipient_repository,
    hash_secret,
)
from app.settings import get_settings, reset_settings_cache
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table

ADDRESS = "oncall@example.com"
OTHER = "ops@example.com"
SINKS = "/v1/alert-sinks"
CONFIRMED_AT = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
REPORTED_AT = CONFIRMED_AT + timedelta(days=1)
REPORTED = "2026-12-02T12:00:00Z"


@pytest.fixture(autouse=True)
def worker_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Build the worker and the app from this test's settings.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        Nothing; the caches are reset on either side.
    """
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    email_feedback_worker.default_repository.cache_clear()
    yield
    email_feedback_worker.default_repository.cache_clear()
    reset_settings_cache()


@pytest.fixture
def recipients(table: Table) -> EmailRecipientRepository:
    """Return the confirmation repository, with both orgs' addresses confirmed.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    repository = email_recipient_repository(get_settings())
    for org_id in (ORG_A, ORG_B):
        for address in (ADDRESS, OTHER):
            _confirm(repository, org_id, address, CONFIRMED_AT)
    return repository


def _confirm(repository: EmailRecipientRepository, org_id: str, address: str, at: datetime) -> None:
    """Mail an address a link and confirm it.

    Args:
        repository: The confirmation repository.
        org_id: The org.
        address: The address.
        at: When.
    """
    token_hash = hash_secret("secret")
    assert repository.mark_sent(org_id, address, token_hash=token_hash, sent_at=at)
    assert repository.confirm(org_id, address, token_hash=token_hash, now=at)


def _mail(org_id: str | None = ORG_A, destination: tuple[str, ...] = (ADDRESS, OTHER)) -> dict[str, Any]:
    """Build the part of an SES event describing the email.

    Args:
        org_id: The org tag, or None to send without one.
        destination: The addresses it was sent to.

    Returns:
        The `mail` object.
    """
    tags = {"ses:configuration-set": ["watchlamp-test-alert-email"]}
    if org_id is not None:
        tags["org_id"] = [org_id]
    return {"messageId": "ses-1", "source": "alerts@watchlamp.dev", "destination": list(destination), "tags": tags}


def _bounce(kind: str = "Permanent", address: str = ADDRESS, sub_type: str = "General", **mail: Any) -> dict[str, Any]:
    """Build an SES bounce event.

    Args:
        kind: The bounce type.
        address: The address that bounced.
        sub_type: The bounce subtype.
        mail: Arguments for `_mail`.

    Returns:
        The event.
    """
    return {
        "eventType": "Bounce",
        "mail": _mail(**mail),
        "bounce": {
            "bounceType": kind,
            "bounceSubType": sub_type,
            "bouncedRecipients": [{"emailAddress": address, "action": "failed", "status": "5.1.1"}],
            "timestamp": "2026-12-02T12:00:00.000Z",
            "feedbackId": "feedback-1",
        },
    }


def _complaint(feedback_type: str | None = "abuse") -> dict[str, Any]:
    """Build an SES complaint event about `ADDRESS`.

    Args:
        feedback_type: The kind of report, or None when the provider gives none.

    Returns:
        The event.
    """
    complaint: dict[str, Any] = {
        "complainedRecipients": [{"emailAddress": ADDRESS}],
        "timestamp": "2026-12-02T12:00:00.000Z",
        "feedbackId": "feedback-1",
    }
    if feedback_type is not None:
        complaint["complaintFeedbackType"] = feedback_type
    return {"eventType": "Complaint", "mail": _mail(), "complaint": complaint}


def _deliver(*bodies: dict[str, Any] | str) -> list[str]:
    """Hand the worker one batch.

    Args:
        bodies: Each record's body, an event or raw text.

    Returns:
        The indexes of the records left for a retry, as message ids.
    """
    records: list[email_feedback_worker.FeedbackRecord] = [
        {"messageId": str(index), "body": body if isinstance(body, str) else json.dumps(body)}
        for index, body in enumerate(bodies)
    ]
    response = email_feedback_worker.handler({"Records": records}, None)
    return [failure["itemIdentifier"] for failure in response["batchItemFailures"]]


@pytest.mark.parametrize(
    ("event", "reason"), [(_bounce(), "bounce"), (_complaint(), "complaint"), (_complaint(None), "complaint")]
)
def test_a_hard_bounce_or_complaint_unconfirms_the_address_in_its_org_only(
    recipients: EmailRecipientRepository, event: dict[str, Any], reason: str
) -> None:
    """The address stops being mailed by its org, with why and when, and nobody else changes."""
    assert _deliver(event) == []

    record = recipients.find(ORG_A, ADDRESS)
    assert record is not None
    assert (record.status, record.unconfirmed_reason, record.unconfirmed_at) == ("pending", reason, REPORTED)
    assert recipients.confirmed(ORG_A, [ADDRESS, OTHER]) == frozenset({OTHER})
    assert recipients.confirmed(ORG_B, [ADDRESS, OTHER]) == frozenset({ADDRESS, OTHER})


@pytest.mark.parametrize(
    "event",
    [
        _bounce("Transient"),
        _bounce("Undetermined"),
        _bounce(sub_type="OnAccountSuppressionList"),
        _complaint("not-spam"),
    ],
)
def test_feedback_that_does_not_condemn_the_address_changes_nothing(
    recipients: EmailRecipientRepository, event: dict[str, Any]
) -> None:
    """A bounce that may deliver later or comes from the shared suppression list, or a not-spam report, is ignored."""
    assert _deliver(event) == []

    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset({ADDRESS})


def test_every_sink_in_the_org_shows_the_bounce(client: TestClient, recipients: EmailRecipientRepository) -> None:
    """Both of the org's sinks report the address unconfirmed with the reason; another org's does not."""
    body = {"type": "email", "enabled": False, "config": {"recipients": [ADDRESS]}}
    for org_id, name in ((ORG_A, "Primary"), (ORG_A, "Backup"), (ORG_B, "Theirs")):
        created = client.post(SINKS, json={"name": name, **body}, headers=auth_headers(org_id))
        assert created.status_code == 201, created.text
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset({ADDRESS})

    _deliver(_bounce())

    ours = [sink["recipient_status"][0] for sink in client.get(SINKS, headers=auth_headers(ORG_A)).json()["items"]]
    theirs = client.get(SINKS, headers=auth_headers(ORG_B)).json()["items"][0]["recipient_status"][0]
    assert len(ours) == 2
    for state in ours:
        assert state["status"] == "pending"
        assert state["unconfirmed_reason"] == "bounce"
        assert state["unconfirmed_at"] == REPORTED
    assert theirs["status"] == "confirmed"
    assert theirs["unconfirmed_reason"] is None


def test_an_old_link_cannot_undo_a_bounce_but_a_new_one_can(recipients: EmailRecipientRepository) -> None:
    """The link mailed before the bounce is void; a fresh link confirms, and a redelivered event is stale."""
    _deliver(_bounce())
    assert not recipients.confirm(ORG_A, ADDRESS, token_hash=hash_secret("secret"), now=REPORTED_AT)

    _confirm(recipients, ORG_A, ADDRESS, REPORTED_AT + timedelta(hours=1))
    assert _deliver(_bounce()) == []

    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset({ADDRESS})


def test_a_bounce_never_replaces_a_complaint(recipients: EmailRecipientRepository) -> None:
    """A bounce reported after a complaint leaves the complaint, while a complaint replaces a bounce."""
    _deliver(_bounce(), _complaint(), _bounce())

    record = recipients.find(ORG_A, ADDRESS)
    assert record is not None
    assert record.unconfirmed_reason == "complaint"


def test_a_report_matches_the_address_whatever_its_case(recipients: EmailRecipientRepository) -> None:
    """SES may report an address in another case or with a display name."""
    _deliver(_bounce(address="On Call <ONCALL@Example.com>"))

    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()


@pytest.mark.parametrize(
    "event",
    [_bounce(org_id=None), _bounce(address="stranger@example.com"), _bounce(destination=("stranger@example.com",))],
)
def test_feedback_naming_no_org_or_no_recipient_changes_nothing(
    recipients: EmailRecipientRepository, event: dict[str, Any]
) -> None:
    """An event that cannot be tied to an org's address is dropped, not retried."""
    assert _deliver(event) == []

    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset({ADDRESS})


def test_a_malformed_event_is_rejected_without_holding_back_the_batch(
    recipients: EmailRecipientRepository, caplog: pytest.LogCaptureFixture
) -> None:
    """Invalid events go back to the queue, valid ones apply, and no address reaches the logs."""
    no_recipients = _bounce()
    no_recipients["bounce"]["bouncedRecipients"] = []
    delivery = {"eventType": "Delivery", "mail": _mail()}

    failed = _deliver("not json", no_recipients, delivery, _bounce("Unheard-of"), _bounce())

    assert failed == ["0", "1", "2", "3"]
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()
    assert ADDRESS not in caplog.text


def test_the_topic_connected_notice_is_dropped(recipients: EmailRecipientRepository) -> None:
    """SES's plain-text notice on connecting the topic is not left to dead-letter."""
    _ = recipients

    assert _deliver("Successfully validated SNS topic for Amazon SES event publishing.") == []
