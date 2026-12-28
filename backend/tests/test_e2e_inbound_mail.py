"""The staging mail reader: finding a run's message in S3 and taking the token from its link."""

from __future__ import annotations

from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import TYPE_CHECKING, Final

import boto3
import pytest
from moto import mock_aws

from app.domains.alerts.email_confirmations import confirmation_link, issue_token, render_confirmation_email
from e2e.inbound_mail import (
    MAX_MESSAGE_BYTES,
    OBJECT_PREFIX,
    ConfirmationLinkError,
    MailNotReceivedError,
    confirmation_token,
    inbound_bucket,
    run_address,
    wait_for_message,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mypy_boto3_s3 import S3Client

API: Final = "https://api.staging.watchlamp.dev"
BUCKET: Final = "watchlamp-staging-inbound-mail-123456789012"
ADDRESS: Final = "e2e-mail+run1@staging.watchlamp.dev"
ORG: Final = "01JB0000000000000000000AAA"


@pytest.fixture
def s3() -> Iterator[S3Client]:
    """Serve an empty mail bucket from moto.

    Yields:
        The client.
    """
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


@dataclass
class FakeTime:
    """A clock that only sleeping moves.

    Attributes:
        now: The current monotonic second.
        slept: Every wait asked for.
    """

    now: float = 0.0
    slept: list[float] = field(default_factory=list)

    def clock(self) -> float:
        """Return the current second.

        Returns:
            The second.
        """
        return self.now

    def sleep(self, seconds: float) -> None:
        """Move the clock on.

        Args:
            seconds: How far.
        """
        self.slept.append(seconds)
        self.now += seconds


def _mail(to: str, text: str = "Hello") -> EmailMessage:
    """Build a message with a plain text and an HTML part.

    Args:
        to: The `To` header.
        text: The plain text.

    Returns:
        The message.
    """
    message = EmailMessage()
    message["From"] = "alerts@staging.watchlamp.dev"
    message["To"] = to
    message["Subject"] = "Test"
    message.set_content(text, cte="quoted-printable")
    message.add_alternative("<p>Hello</p>", subtype="html")
    return message


def _store(s3: S3Client, name: str, body: bytes) -> None:
    """Store one raw message as the receipt rule does.

    Args:
        s3: The S3 client.
        name: The object's name under the prefix.
        body: The raw message.
    """
    s3.put_object(Bucket=BUCKET, Key=f"{OBJECT_PREFIX}{name}", Body=body)


def test_a_run_address_is_a_label_on_the_one_mailbox() -> None:
    assert run_address("staging.watchlamp.dev", "RUN1") == ADDRESS


def test_the_bucket_is_named_after_the_stage_and_account() -> None:
    assert inbound_bucket("/watchlamp-staging/e2e/isolation", "123456789012") == BUCKET


def test_the_message_to_the_address_is_found_among_others(s3: S3Client) -> None:
    _store(s3, "AMAZON_SES_SETUP_NOTIFICATION", b"Subject: Setup\r\n\r\nReady")
    _store(s3, "a", _mail("e2e-mail+other@staging.watchlamp.dev", "other").as_bytes())
    _store(s3, "b", _mail(f"Someone <{ADDRESS.upper()}>", "mine").as_bytes())

    found = wait_for_message(s3, BUCKET, ADDRESS, timeout=0)

    part = found.get_body(preferencelist=("plain",))
    assert part is not None
    assert part.get_content().strip() == "mine"


def test_a_late_message_is_waited_for(s3: S3Client) -> None:
    time = FakeTime()

    def deliver_on_second_wait(seconds: float) -> None:
        time.sleep(seconds)
        if len(time.slept) == 2:
            _store(s3, "late", _mail(ADDRESS).as_bytes())

    wait_for_message(s3, BUCKET, ADDRESS, timeout=60, interval=5, clock=time.clock, sleep=deliver_on_second_wait)

    assert time.slept == [5, 5]


def test_the_wait_is_bounded_and_names_only_a_count(s3: S3Client) -> None:
    _store(s3, "a", _mail("e2e-mail+other@staging.watchlamp.dev", "private words").as_bytes())
    time = FakeTime()

    with pytest.raises(MailNotReceivedError) as raised:
        wait_for_message(s3, BUCKET, ADDRESS, timeout=20, interval=5, clock=time.clock, sleep=time.sleep)

    assert sum(time.slept) <= 20
    assert "1 other message(s)" in str(raised.value)
    assert "private words" not in str(raised.value)


def test_an_oversized_message_is_ignored(s3: S3Client) -> None:
    _store(s3, "big", _mail(ADDRESS, "x" * 70 + "\n" * MAX_MESSAGE_BYTES).as_bytes())

    with pytest.raises(MailNotReceivedError):
        wait_for_message(s3, BUCKET, ADDRESS, timeout=0)


def test_the_token_is_read_from_the_email_the_api_renders() -> None:
    token, _ = issue_token(ORG, ADDRESS)
    text, _ = render_confirmation_email(ADDRESS, confirmation_link(API, token))

    found = confirmation_token(_mail(ADDRESS, text), API)

    assert found.get_secret_value() == token
    assert token not in repr(found)


@pytest.mark.parametrize(
    "text",
    [
        "No link here",
        f"{API}/v1/email-confirmations",
        "https://evil.example/v1/email-confirmations#stolen-value",
        "http://api.staging.watchlamp.dev/v1/email-confirmations#stolen-value",
        f"{API}/v1/other#stolen-value",
        f"{API}/v1/email-confirmations#stolen-value\n{API}/v1/email-confirmations#second-value",
    ],
)
def test_anything_but_one_link_to_the_api_is_refused_without_naming_it(text: str) -> None:
    with pytest.raises(ConfirmationLinkError) as raised:
        confirmation_token(_mail(ADDRESS, text), API)

    assert "value" not in str(raised.value)
