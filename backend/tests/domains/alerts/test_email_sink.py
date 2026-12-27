"""The email sink and its SES sender: rendering, recipients, and how SES failures sort."""

from __future__ import annotations

from typing import TYPE_CHECKING

import boto3
import pytest
from botocore.stub import ANY, Stubber
from pydantic import ValidationError

from app.domains.alerts.registry import Delivery, PermanentDeliveryError, TransientDeliveryError
from app.domains.alerts.ses import EmailMessage, SesEmailSender
from app.domains.alerts.sinks.email import DEDUP_HEADER, EmailSink, EmailSinkConfig
from tests.domains.alerts.conftest import make_event
from tests.domains.alerts.fakes import ORG, FakeConfirmedRecipients, FakeEmailSender, FakeSendCap, make_sink

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mypy_boto3_sesv2 import SESV2Client

pytestmark = pytest.mark.anyio

FROM = "alerts@watchlamp.dev"
BOTH = frozenset({"oncall@example.com", "ops@example.com"})


def _sink(
    sender: FakeEmailSender,
    from_address: str = FROM,
    *,
    confirmed: frozenset[str] = BOTH,
    cap: FakeSendCap | None = None,
) -> EmailSink:
    """Build an email sink whose recipients confirmed and whose cap has room.

    Args:
        sender: The fake sender.
        from_address: The From address.
        confirmed: The addresses that confirmed.
        cap: The allowance, or None for a roomy one.

    Returns:
        The sink.
    """
    allowance = cap if cap is not None else FakeSendCap()
    return EmailSink(sender, from_address, recipients=FakeConfirmedRecipients(confirmed), cap=allowance)


def _delivery(action: str = "trigger") -> Delivery:
    """Build an email delivery to two recipients.

    Args:
        action: `trigger` or `resolve`.

    Returns:
        The delivery.
    """
    config = EmailSinkConfig(recipients=["oncall@example.com", "ops@example.com"])
    event = make_event("resolve" if action == "resolve" else "trigger")
    return Delivery(sink=make_sink("email").sink, config=config, event=event)


async def test_a_trigger_is_rendered_and_sent_to_every_recipient() -> None:
    """The opening email goes to the configured recipients, tagged with the dedup key."""
    sender = FakeEmailSender()

    result = await _sink(sender).trigger(_delivery())

    assert result.status == "delivered"
    assert result.external_id == "ses-1"
    (message,) = sender.sent
    assert message.sender == FROM
    assert message.recipients == ("oncall@example.com", "ops@example.com")
    assert message.subject.startswith("[Watchlamp] Down")
    assert "api.example.com is down" in message.text
    assert message.headers == {DEDUP_HEADER: "org1:mon1:inc1"}


async def test_a_resolve_renders_the_recovery() -> None:
    """The resolution email reads as a recovery."""
    sender = FakeEmailSender()

    await _sink(sender).resolve(_delivery("resolve"))

    assert sender.sent[0].subject.startswith("[Watchlamp] Resolved")


async def test_an_update_is_skipped() -> None:
    """Email sends no updates."""
    sender = FakeEmailSender()

    result = await _sink(sender).update(_delivery())

    assert result.status == "skipped"
    assert sender.sent == []


async def test_no_from_address_is_retried() -> None:
    """Without a verified From address, the delivery waits rather than being dropped."""
    with pytest.raises(TransientDeliveryError):
        await _sink(FakeEmailSender(), "").trigger(_delivery())


async def test_unconfirmed_recipients_receive_no_alert() -> None:
    """With nobody confirmed, nothing is sent and the delivery is skipped without spending the cap."""
    sender = FakeEmailSender()
    cap = FakeSendCap()

    result = await _sink(sender, confirmed=frozenset(), cap=cap).trigger(_delivery())

    assert (result.status, result.detail) == ("skipped", "no recipient has confirmed alert email")
    assert sender.sent == []
    assert cap.taken == []


async def test_only_confirmed_recipients_are_sent_to() -> None:
    """An unconfirmed recipient is left out of the email, and the outcome says so."""
    sender = FakeEmailSender()
    cap = FakeSendCap()

    result = await _sink(sender, confirmed=frozenset({"ops@example.com"}), cap=cap).trigger(_delivery())

    assert result.status == "delivered"
    assert result.detail == "1 unconfirmed recipients left out"
    assert sender.sent[0].recipients == ("ops@example.com",)
    assert cap.taken == [("org-a", 1)]


async def test_a_send_past_the_daily_cap_is_dropped() -> None:
    """When the org's allowance cannot cover every recipient, nothing is sent and it is recorded."""
    sender = FakeEmailSender()

    result = await _sink(sender, cap=FakeSendCap(remaining=1)).trigger(_delivery())

    assert (result.status, result.detail) == ("dropped_for_cap", "the org's daily alert email cap is reached")
    assert sender.sent == []


async def test_without_confirmations_or_a_cap_nothing_is_sent() -> None:
    """A sink built with no confirmation store or cap fails closed."""
    sender = FakeEmailSender()

    unconfirmed = await EmailSink(sender, FROM, recipients=None, cap=FakeSendCap()).trigger(_delivery())
    uncapped = await EmailSink(sender, FROM, recipients=FakeConfirmedRecipients(BOTH), cap=None).trigger(_delivery())

    assert (unconfirmed.status, uncapped.status) == ("skipped", "dropped_for_cap")
    assert sender.sent == []


@pytest.mark.parametrize(
    "address",
    ["not-an-address", "a@b", "victim@example.com\r\nBcc: x@evil.test", "a b@example.com", "x@example.com,y@ex.com"],
)
def test_recipients_that_could_inject_headers_are_refused(address: str) -> None:
    """Each recipient is one plain address; CR, LF, spaces and lists are refused."""
    with pytest.raises(ValidationError):
        EmailSinkConfig(recipients=[address])


def test_recipients_are_deduplicated_by_lowercased_domain() -> None:
    """The same address twice is one recipient."""
    config = EmailSinkConfig(recipients=["Ops@Example.COM", "Ops@example.com"])

    assert config.recipients == ["Ops@example.com"]
    assert config.secret_values() == {}


@pytest.fixture
def ses(aws_credentials: None) -> Iterator[tuple[SESV2Client, Stubber]]:
    """An SES v2 client with a stubber, so nothing reaches AWS.

    Args:
        aws_credentials: Fake credentials.

    Yields:
        The client and its activated stubber.
    """
    _ = aws_credentials
    client: SESV2Client = boto3.client("sesv2", region_name="us-west-2")
    with Stubber(client) as stubber:
        yield client, stubber


MESSAGE = EmailMessage(
    org_id=ORG,
    sender=FROM,
    recipients=("a@example.com",),
    subject="s",
    text="t",
    html="<p>t</p>",
    headers={"X-K": "v"},
)


def test_ses_returns_the_message_id(ses: tuple[SESV2Client, Stubber]) -> None:
    """A sent email answers with its SES message id."""
    client, stubber = ses
    stubber.add_response("send_email", {"MessageId": "ses-abc"})

    assert SesEmailSender(client).send(MESSAGE) == "ses-abc"


def test_ses_sends_through_the_configuration_set_tagged_with_the_org(ses: tuple[SESV2Client, Stubber]) -> None:
    """Every send names the configuration set and the org, so its bounces can be traced back."""
    client, stubber = ses
    stubber.add_response(
        "send_email",
        {"MessageId": "ses-abc"},
        {
            "ConfigurationSetName": "watchlamp-test-alert-email",
            "EmailTags": [{"Name": "org_id", "Value": ORG}],
            "FromEmailAddress": FROM,
            "Destination": {"ToAddresses": ["a@example.com"]},
            "Content": ANY,
        },
    )

    SesEmailSender(client, configuration_set="watchlamp-test-alert-email").send(MESSAGE)

    stubber.assert_no_pending_responses()


def test_ses_rejecting_the_message_is_permanent(ses: tuple[SESV2Client, Stubber]) -> None:
    """A message SES will never accept is dropped without disabling the sink."""
    client, stubber = ses
    stubber.add_client_error("send_email", service_error_code="MessageRejected", http_status_code=400)

    with pytest.raises(PermanentDeliveryError) as raised:
        SesEmailSender(client).send(MESSAGE)
    assert raised.value.disable_sink is False


def test_ses_throttling_is_transient(ses: tuple[SESV2Client, Stubber]) -> None:
    """A throttle or server error is retried."""
    client, stubber = ses
    stubber.add_client_error("send_email", service_error_code="TooManyRequestsException", http_status_code=429)

    with pytest.raises(TransientDeliveryError):
        SesEmailSender(client).send(MESSAGE)
