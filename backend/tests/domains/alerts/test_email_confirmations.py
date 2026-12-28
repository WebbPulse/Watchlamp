"""Email recipient confirmation: tokens, the confirmation record, the daily cap and the mailer."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest

from app.domains.alerts.email_confirmations import (
    CONFIRMATION_PATH,
    CONFIRMATION_SUBJECT,
    RESEND_COOLDOWN,
    TOKEN_TTL,
    ConfirmationMailer,
    DailyEmailCap,
    EmailRecipientRepository,
    RecipientRecord,
    ResendOutcome,
    email_recipient_repository,
    hash_secret,
    issue_token,
    parse_token,
)
from app.domains.alerts.registry import DeliveryError, PermanentDeliveryError, TransientDeliveryError
from app.domains.alerts.ses import EmailMessage, TransientRefusalError
from app.settings import get_settings
from tests.domains.alerts.fakes import ORG, FakeEmailSender, FakeSendCap

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
ADDRESS = "oncall@example.com"
API = "https://api.watchlamp.dev"


@pytest.fixture
def repository(table: Table) -> EmailRecipientRepository:
    """Return the confirmation repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    return email_recipient_repository(get_settings())


def _secret(token: str) -> str:
    """Read the secret out of a token.

    Args:
        token: The token.

    Returns:
        Its secret.
    """
    claim = parse_token(token)
    assert claim is not None
    return claim.secret


def test_a_token_names_its_org_and_address_and_stores_only_a_hash() -> None:
    """The token round-trips the org and address; the stored value is the secret's hash."""
    token, token_hash = issue_token(ORG, ADDRESS)

    claim = parse_token(token)

    assert claim is not None
    assert (claim.org_id, claim.address) == (ORG, ADDRESS)
    assert token_hash == hash_secret(claim.secret)
    assert claim.secret not in token_hash


@pytest.mark.parametrize(
    "token", ["", "nodot", ".secret", "c3ViamVjdA.", "!!!.secret", "b25lbGluZQ.secret", "\u00e9.x"]
)
def test_malformed_tokens_are_refused(token: str) -> None:
    """A token without both parts, or whose subject is not an org and address, names nothing."""
    assert parse_token(token) is None


def test_a_matching_link_confirms_only_once(repository: EmailRecipientRepository) -> None:
    """Following the link confirms the address and spends the link, leaving no hash behind."""
    token, token_hash = issue_token(ORG, ADDRESS)
    assert repository.mark_sent(ORG, ADDRESS, token_hash=token_hash, sent_at=NOW)
    assert repository.confirmed(ORG, [ADDRESS]) == frozenset()

    assert repository.confirm(ORG, ADDRESS, token_hash=hash_secret(_secret(token)), now=NOW)
    assert not repository.confirm(ORG, ADDRESS, token_hash=hash_secret(_secret(token)), now=NOW)

    record = repository.find(ORG, ADDRESS)
    assert record is not None
    assert (record.token_hash, record.token_expires_at) == (None, None)

    assert repository.confirmed(ORG, [ADDRESS, "other@example.com"]) == frozenset({ADDRESS})
    assert repository.confirmed("org-b", [ADDRESS]) == frozenset()


def test_a_wrong_or_expired_link_does_not_confirm(repository: EmailRecipientRepository) -> None:
    """A different secret, an expired link, or an address never mailed confirms nothing."""
    token, token_hash = issue_token(ORG, ADDRESS)
    repository.mark_sent(ORG, ADDRESS, token_hash=token_hash, sent_at=NOW)

    assert not repository.confirm(ORG, ADDRESS, token_hash=hash_secret("guess"), now=NOW)
    assert not repository.confirm(ORG, ADDRESS, token_hash=hash_secret(_secret(token)), now=NOW + TOKEN_TTL)
    assert not repository.confirm(ORG, "never@example.com", token_hash=token_hash, now=NOW)
    assert repository.confirmed(ORG, [ADDRESS]) == frozenset()


def test_a_confirmed_address_is_never_put_back_to_pending(repository: EmailRecipientRepository) -> None:
    """Storing a new link for an address that already confirmed is refused."""
    token, token_hash = issue_token(ORG, ADDRESS)
    repository.mark_sent(ORG, ADDRESS, token_hash=token_hash, sent_at=NOW)
    repository.confirm(ORG, ADDRESS, token_hash=hash_secret(_secret(token)), now=NOW)

    assert not repository.mark_sent(ORG, ADDRESS, token_hash=hash_secret("new"), sent_at=NOW)
    assert repository.confirmed(ORG, [ADDRESS]) == frozenset({ADDRESS})


def test_the_cap_is_all_or_nothing_per_day(repository: EmailRecipientRepository) -> None:
    """Takes fill the day's allowance; one that would pass it takes nothing; a new day starts over."""
    clock = [NOW]
    cap = DailyEmailCap(repository, limit=5, clock=lambda: clock[0])

    assert cap.take(ORG, 3)
    assert not cap.take(ORG, 3)
    assert cap.take(ORG, 2)
    assert not cap.take(ORG, 1)
    assert cap.take("org-b", 5)
    assert repository.sent_on(ORG, date(2026, 12, 9)) == 5

    clock[0] = NOW + timedelta(days=1)
    assert cap.take(ORG, 5)
    assert not cap.take(ORG, 6)


def _mailer(
    repository: EmailRecipientRepository,
    sender: FakeEmailSender,
    *,
    cap: FakeSendCap | None = None,
    from_address: str = "alerts@watchlamp.dev",
    clock: list[datetime] | None = None,
) -> ConfirmationMailer:
    """Build a mailer over the repository and fakes.

    Args:
        repository: The confirmation repository.
        sender: The fake sender.
        cap: The allowance, or None for a roomy one.
        from_address: The From address.
        clock: A one-item list holding the current time, or None for `NOW`.

    Returns:
        The mailer.
    """
    now = clock if clock is not None else [NOW]
    return ConfirmationMailer(
        repository=repository,
        sender=sender,
        from_address=from_address,
        api_url=API,
        cap=cap if cap is not None else FakeSendCap(),
        clock=lambda: now[0],
    )


def test_unconfirmed_recipients_receive_only_the_confirmation_mail(repository: EmailRecipientRepository) -> None:
    """Each unconfirmed address gets one confirmation mail whose link confirms it."""
    sender = FakeEmailSender()
    cap = FakeSendCap()

    mailed = _mailer(repository, sender, cap=cap).request(ORG, [ADDRESS, "ops@example.com"])

    assert mailed == [ADDRESS, "ops@example.com"]
    assert [message.recipients for message in sender.sent] == [(ADDRESS,), ("ops@example.com",)]
    assert cap.taken == [(ORG, 1), (ORG, 1)]
    message = sender.sent[0]
    assert message.subject == CONFIRMATION_SUBJECT
    link = next(line for line in message.text.splitlines() if line.startswith(f"{API}{CONFIRMATION_PATH}#"))
    token = urlsplit(link).fragment
    assert repository.confirm(ORG, ADDRESS, token_hash=hash_secret(_secret(token)), now=NOW)


def test_confirmed_and_recently_mailed_addresses_are_not_mailed(repository: EmailRecipientRepository) -> None:
    """A confirmed address is never mailed again; a pending one waits out the cooldown."""
    sender = FakeEmailSender()
    clock = [NOW]
    mailer = _mailer(repository, sender, clock=clock)
    mailer.request(ORG, [ADDRESS])
    token, token_hash = issue_token(ORG, "ops@example.com")
    repository.mark_sent(ORG, "ops@example.com", token_hash=token_hash, sent_at=NOW)
    repository.confirm(ORG, "ops@example.com", token_hash=hash_secret(_secret(token)), now=NOW)

    assert mailer.request(ORG, [ADDRESS, "ops@example.com"]) == []
    clock[0] = NOW + RESEND_COOLDOWN
    assert mailer.request(ORG, [ADDRESS, "ops@example.com"]) == [ADDRESS]
    assert len(sender.sent) == 2


def test_confirmation_mail_stops_at_the_cap(repository: EmailRecipientRepository) -> None:
    """Confirmations spend the org's allowance, and none is sent once it is gone."""
    sender = FakeEmailSender()

    mailed = _mailer(repository, sender, cap=FakeSendCap(remaining=1)).request(ORG, [ADDRESS, "ops@example.com"])

    assert mailed == [ADDRESS]
    assert repository.find(ORG, "ops@example.com") is None


def test_nothing_is_mailed_without_a_from_address(repository: EmailRecipientRepository) -> None:
    """Until a From address is configured, no confirmation is sent or recorded."""
    sender = FakeEmailSender()

    assert _mailer(repository, sender, from_address="").request(ORG, [ADDRESS]) == []
    assert sender.sent == []
    assert repository.find(ORG, ADDRESS) is None


def test_a_failed_send_is_not_reported_as_mailed(repository: EmailRecipientRepository) -> None:
    """When SES fails, the address is left pending for a later save."""
    sender = FakeEmailSender(error=TransientRefusalError("SES failed: Throttling"))

    assert _mailer(repository, sender).request(ORG, [ADDRESS]) == []
    record = repository.find(ORG, ADDRESS)
    assert record is not None
    assert record.status == "pending"


def test_records_are_read_for_many_addresses_in_one_org(repository: EmailRecipientRepository) -> None:
    """A batch read answers each mailed address once, only for the org asked about."""
    mailer = _mailer(repository, FakeEmailSender())
    mailer.request(ORG, [ADDRESS, "ops@example.com"])
    mailer.request("org-b", ["theirs@example.com"])

    records = repository.records_for(ORG, [ADDRESS, ADDRESS, "ops@example.com", "theirs@example.com"])

    assert set(records) == {ADDRESS, "ops@example.com"}
    assert repository.records_for(ORG, []) == {}


def test_a_link_cannot_be_stored_twice_within_the_cooldown(repository: EmailRecipientRepository) -> None:
    """Of two requests that both saw no recent email, only the first stores a link to send."""
    assert repository.mark_sent(ORG, ADDRESS, token_hash=hash_secret("first"), sent_at=NOW)

    assert not repository.mark_sent(ORG, ADDRESS, token_hash=hash_secret("second"), sent_at=NOW)
    assert repository.mark_sent(ORG, ADDRESS, token_hash=hash_secret("third"), sent_at=NOW + RESEND_COOLDOWN)


def test_a_resend_reports_how_long_the_cooldown_has_left(repository: EmailRecipientRepository) -> None:
    """A resend within the cooldown sends and spends nothing, and says when to try again."""
    sender = FakeEmailSender()
    cap = FakeSendCap()
    clock = [NOW]
    mailer = _mailer(repository, sender, cap=cap, clock=clock)
    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("sent")

    clock[0] = NOW + timedelta(minutes=20)

    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("cooldown", retry_after=40 * 60)
    assert len(sender.sent) == 1
    assert cap.taken == [(ORG, 1)]


def test_a_failed_send_keeps_when_the_last_email_really_went_out(repository: EmailRecipientRepository) -> None:
    """A send SES refuses leaves the earlier send time, and does not start a new cooldown."""
    sender = FakeEmailSender(error=TransientRefusalError("SES failed: Throttling"))
    clock = [NOW]
    mailer = _mailer(repository, sender, clock=clock)

    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("failed")
    never = repository.find(ORG, ADDRESS)
    assert never is not None
    assert never.last_sent_at is None

    sender.error = None
    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("sent")
    sender.error = TransientRefusalError("SES failed: Throttling")
    clock[0] = NOW + RESEND_COOLDOWN
    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("failed")
    earlier = repository.find(ORG, ADDRESS)
    assert earlier is not None
    assert earlier.last_sent_at == "2026-12-09T12:00:00Z"


def _mailed_token(sender: FakeEmailSender) -> str:
    """Read the token out of the last confirmation email sent.

    Args:
        sender: The fake sender.

    Returns:
        The token in its link.
    """
    text = sender.sent[-1].text
    link = next(line for line in text.splitlines() if line.startswith(f"{API}{CONFIRMATION_PATH}#"))
    return urlsplit(link).fragment


@pytest.mark.parametrize(
    "refusal",
    [
        TransientRefusalError("SES failed: Throttling"),
        PermanentDeliveryError("SES rejected the message: MessageRejected", disable_sink=False),
    ],
)
def test_a_refused_resend_leaves_the_earlier_link_working(
    repository: EmailRecipientRepository, refusal: DeliveryError
) -> None:
    """The link already in the recipient's inbox survives a resend that sent nothing."""
    sender = FakeEmailSender()
    clock = [NOW]
    mailer = _mailer(repository, sender, clock=clock)
    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("sent")
    before = repository.find(ORG, ADDRESS)
    token = _mailed_token(sender)

    sender.error = refusal
    clock[0] = NOW + RESEND_COOLDOWN
    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("failed")

    assert repository.find(ORG, ADDRESS) == before
    assert repository.confirm(ORG, ADDRESS, token_hash=hash_secret(_secret(token)), now=clock[0])


def test_a_refused_first_send_leaves_no_link(repository: EmailRecipientRepository) -> None:
    """With no earlier link to put back, a refused send leaves none behind."""
    sender = FakeEmailSender(error=TransientRefusalError("SES failed: Throttling"))

    assert _mailer(repository, sender).resend(ORG, ADDRESS) == ResendOutcome("failed")

    assert repository.find(ORG, ADDRESS) == RecipientRecord(address=ADDRESS, status="pending")


def test_a_send_that_may_have_gone_out_keeps_the_cooldown_and_its_link(repository: EmailRecipientRepository) -> None:
    """After a timeout the email may have arrived, so it counts as sent and its link confirms."""
    sent: list[EmailMessage] = []

    class TimingOut(FakeEmailSender):
        """Takes the message, then loses the answer."""

        def send(self, message: EmailMessage) -> str:
            """Record the message and time out.

            Args:
                message: The message.

            Returns:
                Never.

            Raises:
                TransientDeliveryError: Always.
            """
            sent.append(message)
            msg = "SES unreachable: ReadTimeoutError"
            raise TransientDeliveryError(msg)

    mailer = _mailer(repository, TimingOut())

    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("failed")
    assert mailer.resend(ORG, ADDRESS) == ResendOutcome("cooldown", retry_after=60 * 60)
    assert len(sent) == 1
    token = _mailed_token(FakeEmailSender(sent=sent))
    assert repository.confirm(ORG, ADDRESS, token_hash=hash_secret(_secret(token)), now=NOW)
