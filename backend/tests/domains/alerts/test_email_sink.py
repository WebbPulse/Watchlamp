"""The email sink and its SES sender: rendering, recipients, and how SES failures sort."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import boto3
import pytest
from botocore.exceptions import ReadTimeoutError
from botocore.stub import ANY, Stubber
from pydantic import ValidationError

from app.domains.alerts.registry import Delivery, PermanentDeliveryError, TransientDeliveryError
from app.domains.alerts.ses import EmailMessage, SesEmailSender, TransientRefusalError
from app.domains.alerts.sinks.email import DEDUP_HEADER, EmailSink, EmailSinkConfig
from app.domains.alerts.unsubscribe_links import UnsubscribeLinks, issue_token, unsubscribe_key
from app.settings import Settings
from tests.domains.alerts.conftest import make_event
from tests.domains.alerts.fakes import (
    LINKS,
    ORG,
    UNSUBSCRIBE_KEY,
    FakeConfirmedRecipients,
    FakeEmailSender,
    FakeLedger,
    FakeSendCap,
    make_sink,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from botocore.awsrequest import AWSPreparedRequest
    from botocore.httpsession import URLLib3Session
    from mypy_boto3_sesv2 import SESV2Client

pytestmark = pytest.mark.anyio

FROM = "alerts@watchlamp.dev"
BOTH = frozenset({"oncall@example.com", "ops@example.com"})


class FlakySender(FakeEmailSender):
    """A sender that fails for some recipients and records the rest."""

    def __init__(self, errors: dict[str, Exception]) -> None:
        """Set who fails.

        Args:
            errors: The error to raise, by recipient.
        """
        super().__init__()
        self._errors = errors

    def send(self, message: EmailMessage) -> str:
        """Fail for a configured recipient, else record the message.

        Args:
            message: The email.

        Returns:
            The fake message id.
        """
        error = self._errors.get(message.recipients[0])
        if error is not None:
            raise error
        return super().send(message)


def _sink(
    sender: FakeEmailSender,
    from_address: str = FROM,
    *,
    confirmed: frozenset[str] = BOTH,
    cap: FakeSendCap | None = None,
    ledger: FakeLedger | None = None,
) -> EmailSink:
    """Build an email sink whose recipients confirmed and whose cap has room.

    Args:
        sender: The fake sender.
        from_address: The From address.
        confirmed: The addresses that confirmed.
        cap: The allowance, or None for a roomy one.
        ledger: Who unsubscribed or was reached, or None for nobody.

    Returns:
        The sink.
    """
    return EmailSink(
        sender,
        from_address,
        recipients=FakeConfirmedRecipients(confirmed),
        cap=cap if cap is not None else FakeSendCap(),
        links=LINKS,
        ledger=ledger if ledger is not None else FakeLedger(),
    )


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


async def test_each_recipient_gets_their_own_message_and_unsubscribe_link() -> None:
    """A trigger mails each recipient apart, with a link signed for them and no address in any URL."""
    sender = FakeEmailSender()

    result = await _sink(sender).trigger(_delivery())

    assert (result.status, result.external_id, result.detail) == ("delivered", "ses-1", None)
    assert [message.recipients for message in sender.sent] == [("oncall@example.com",), ("ops@example.com",)]
    for message in sender.sent:
        token = issue_token(UNSUBSCRIBE_KEY, "org-a", "sink-1", message.recipients[0])
        assert (message.org_id, message.sender) == (ORG, FROM)
        assert message.subject.startswith("[Watchlamp] Down")
        assert "api.example.com is down" in message.text
        assert message.headers == {
            DEDUP_HEADER: "org1:mon1:inc1",
            "List-Unsubscribe": f"<https://api.watchlamp.dev/v1/email-unsubscribes/one-click?token={token}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
        assert f"https://api.watchlamp.dev/v1/email-unsubscribes#{token}" in message.text
        assert "https://watchlamp.dev/privacy" in message.html
        assert "https://watchlamp.dev/terms" in message.html
        assert "example.com" not in token
        assert "@" not in f"{message.text}{message.html}{message.headers}"


async def test_unsubscribed_recipients_are_left_out() -> None:
    """A recipient who left the sink gets nothing, and the outcome counts them."""
    sender = FakeEmailSender()
    cap = FakeSendCap()

    result = await _sink(sender, cap=cap, ledger=FakeLedger(left=frozenset({"ops@example.com"}))).trigger(_delivery())

    assert (result.status, result.detail) == ("delivered", "1 unsubscribed recipients left out")
    assert [message.recipients for message in sender.sent] == [("oncall@example.com",)]
    assert cap.taken == [("org-a", 1)]


async def test_respelling_someone_who_left_does_not_reach_them() -> None:
    """A confirmed recipient that differs only in case from one that left is left out."""
    sender = FakeEmailSender()
    recipients = ["OnCall@example.com", "ops@example.com"]
    delivery = replace(_delivery(), config=EmailSinkConfig(recipients=recipients))
    ledger = FakeLedger(left=frozenset({"oncall@example.com"}))

    await _sink(sender, confirmed=frozenset(recipients), ledger=ledger).trigger(delivery)

    assert [message.recipients for message in sender.sent] == [("ops@example.com",)]


async def test_a_sink_everyone_left_is_skipped() -> None:
    """With every confirmed recipient unsubscribed, nothing is sent."""
    sender = FakeEmailSender()

    result = await _sink(sender, ledger=FakeLedger(left=BOTH)).trigger(_delivery())

    assert (result.status, result.detail) == ("skipped", "every confirmed recipient unsubscribed")
    assert sender.sent == []


async def test_a_retry_skips_recipients_already_reached() -> None:
    """When a send fails part way, the retry mails and charges only for the rest."""
    ledger, cap = FakeLedger(), FakeSendCap()
    flaky = FlakySender({"ops@example.com": TransientDeliveryError("SES failed: Throttling")})
    with pytest.raises(TransientDeliveryError):
        await _sink(flaky, ledger=ledger, cap=cap).trigger(_delivery())

    healthy = FakeEmailSender()
    retried = await _sink(healthy, ledger=ledger, cap=cap).trigger(_delivery())
    again = await _sink(healthy, ledger=ledger, cap=cap).trigger(_delivery())
    resolved = await _sink(healthy, ledger=ledger, cap=cap).resolve(_delivery("resolve"))

    assert [message.recipients for message in flaky.sent] == [("oncall@example.com",)]
    assert (retried.status, again.status, resolved.status) == ("delivered", "delivered", "delivered")
    assert [message.recipients for message in healthy.sent] == [
        ("ops@example.com",),
        ("oncall@example.com",),
        ("ops@example.com",),
    ]
    assert cap.taken == [("org-a", 2), ("org-a", 1), ("org-a", 2)]


async def test_one_refused_message_does_not_hold_back_the_others() -> None:
    """The provider refusing one recipient leaves the rest delivered; refusing all is permanent."""
    refusal = PermanentDeliveryError("SES rejected the email: MessageRejected", disable_sink=False)
    partly = FlakySender({"oncall@example.com": refusal})

    result = await _sink(partly).trigger(_delivery())

    assert (result.status, result.detail) == ("delivered", "1 rejected recipients left out")
    assert [message.recipients for message in partly.sent] == [("ops@example.com",)]
    with pytest.raises(PermanentDeliveryError):
        await _sink(FlakySender(dict.fromkeys(BOTH, refusal))).trigger(_delivery())


async def test_a_failed_record_does_not_fail_a_sent_email(caplog: pytest.LogCaptureFixture) -> None:
    """Failing to record a recipient is logged without the address, and the delivery stands."""
    sender = FakeEmailSender()

    result = await _sink(sender, ledger=FakeLedger(error=RuntimeError("oncall@example.com"))).trigger(_delivery())

    assert result.status == "delivered"
    assert len(sender.sent) == 2
    assert "its recipient was not recorded" in caplog.text
    assert "example.com" not in caplog.text


@pytest.mark.parametrize(
    "links",
    [
        None,
        UnsubscribeLinks(api_url="", site_url="https://watchlamp.dev", key=lambda: UNSUBSCRIBE_KEY),
        UnsubscribeLinks(api_url="http://localhost", site_url="https://watchlamp.dev", key=lambda: UNSUBSCRIBE_KEY),
        UnsubscribeLinks(api_url="https://api.watchlamp.dev", site_url="", key=lambda: UNSUBSCRIBE_KEY),
        UnsubscribeLinks(
            api_url="https://api.watchlamp.dev",
            site_url="https://watchlamp.dev",
            key=lambda: unsubscribe_key(Settings(envelope_master_key=None, envelope_master_secret_id="")),
        ),
    ],
)
async def test_no_email_goes_out_without_an_unsubscribe_link(links: UnsubscribeLinks | None) -> None:
    """When a link cannot be built the delivery waits, and spends nothing."""
    sender, cap = FakeEmailSender(), FakeSendCap()
    sink = EmailSink(sender, FROM, recipients=FakeConfirmedRecipients(BOTH), cap=cap, links=links, ledger=FakeLedger())

    with pytest.raises(TransientDeliveryError):
        await sink.trigger(_delivery())

    assert (sender.sent, cap.taken) == ([], [])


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

    unconfirmed = await EmailSink(
        sender, FROM, recipients=None, cap=FakeSendCap(), links=LINKS, ledger=FakeLedger()
    ).trigger(_delivery())
    uncapped = await EmailSink(
        sender, FROM, recipients=FakeConfirmedRecipients(BOTH), cap=None, links=LINKS, ledger=FakeLedger()
    ).trigger(_delivery())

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


@pytest.mark.parametrize(
    ("status", "metadata", "refused"),
    [
        (429, {}, True),
        (400, {"RetryAttempts": 0}, True),
        (429, {"RetryAttempts": 1}, False),
        (408, {}, False),
        (500, {}, False),
        (503, {}, False),
    ],
)
def test_only_an_answer_that_ses_took_nothing_is_a_refusal(
    ses: tuple[SESV2Client, Stubber],
    status: int,
    metadata: dict[str, int],
    refused: bool,  # noqa: FBT001
) -> None:
    """A server error, a request timeout or an earlier attempt may have sent the email."""
    client, stubber = ses
    stubber.add_client_error(
        "send_email", service_error_code="Throttling", http_status_code=status, response_meta=metadata
    )

    with pytest.raises(TransientDeliveryError) as raised:
        SesEmailSender(client).send(MESSAGE)
    assert isinstance(raised.value, TransientRefusalError) is refused


@pytest.mark.parametrize("single_attempt", [True, False])
def test_a_single_attempt_sender_never_retries_a_timeout(
    aws_credentials: None,
    monkeypatch: pytest.MonkeyPatch,
    single_attempt: bool,  # noqa: FBT001
) -> None:
    """The SDK repeats a timed-out send by itself unless told not to, and a timeout is no refusal."""
    _ = aws_credentials
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    attempts: list[str] = []

    def time_out(_session: URLLib3Session, request: AWSPreparedRequest) -> None:
        """Lose the answer to a request.

        Args:
            _session: The HTTP session.
            request: The request.

        Raises:
            ReadTimeoutError: Always.
        """
        attempts.append(request.url)
        raise ReadTimeoutError(endpoint_url=request.url)

    monkeypatch.setattr("botocore.httpsession.URLLib3Session.send", time_out)

    with pytest.raises(TransientDeliveryError) as raised:
        SesEmailSender(single_attempt=single_attempt).send(MESSAGE)
    assert not isinstance(raised.value, TransientRefusalError)
    assert (len(attempts) == 1) is single_attempt
