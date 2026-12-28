"""Email recipient confirmation and the per-org daily alert email cap.

An address receives Watchlamp alert email only after it confirms, through a link mailed
when a sink naming it is saved. Confirmation is per org and address, so one confirmation
covers every sink in the org that names the address. The link carries a random secret
whose SHA-256 alone is stored; it confirms once, within `TOKEN_TTL`, and sits in the URL
fragment so no request path ever holds it. A fresh one is mailed at most once per
`RESEND_COOLDOWN`. A send the provider certainly refused starts no cooldown and leaves the
link before it working; one that may have gone out, such as a timeout, does neither. An address
that reported the org's email as spam is never mailed another; one that bounced may be.

Every email Watchlamp sends for an org, confirmations included, counts each recipient
against the org's daily cap. The counter is one item per org and UTC day, incremented under
a condition, so concurrent senders cannot overshoot it, and DynamoDB expires it afterwards.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from html import escape
from math import ceil
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict
from webbpulse.dynamodb import ConditionFailed, Repository, ttl_at

from app.db import TABLE
from app.domains.alerts.records import RecipientStatus, UnconfirmedReason  # noqa: TC001
from app.domains.alerts.registry import DeliveryError, PermanentDeliveryError
from app.domains.alerts.ses import EmailMessage, TransientRefusalError
from app.domains.incidents.repository import org_pk

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from app.domains.alerts.ses import EmailSender
    from app.settings import Settings

_log: Final = logging.getLogger(__name__)

RECIPIENT_PREFIX: Final = "EMAILRCPT#"
CAP_PREFIX: Final = "EMAILCAP#"
CONFIRMATION_PATH: Final = "/v1/email-confirmations"
TOKEN_TTL: Final = timedelta(days=7)
RESEND_COOLDOWN: Final = timedelta(hours=1)
CAP_RETENTION: Final = timedelta(days=2)
SECRET_BYTES: Final = 32
CONFIRMATION_SUBJECT: Final = "[Watchlamp] Confirm you want alert email"

ResendRefusal = Literal["confirmed", "complained", "cooldown", "capped", "failed", "unconfigured"]
ResendStatus = Literal["sent"] | ResendRefusal


def _utc_now() -> datetime:
    """Return the current UTC time.

    Returns:
        The time.
    """
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    """Render a time as a second-precision UTC timestamp that sorts as text.

    Args:
        moment: An aware datetime.

    Returns:
        The timestamp, such as `2026-12-09T07:04:24Z`.
    """
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class RecipientRecord(BaseModel):
    """Whether one address in one org has confirmed it wants alert email.

    A validation error omits the stored values, so a logged traceback never names the address.

    Attributes:
        address: The address, as sink configurations normalize it.
        status: `pending` until the link is followed, then `confirmed`.
        token_hash: The SHA-256 of the latest link's secret, until it is used.
        token_expires_at: When the latest link stops confirming a pending address.
        last_sent_at: When the latest confirmation email was sent.
        confirmed_at: When the address confirmed, if it has.
        unconfirmed_reason: Why a bounce or complaint last took the address back to `pending`.
        unconfirmed_at: When that was reported.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    address: str
    status: RecipientStatus
    token_hash: str | None = None
    token_expires_at: str | None = None
    last_sent_at: str | None = None
    confirmed_at: str | None = None
    unconfirmed_reason: UnconfirmedReason | None = None
    unconfirmed_at: str | None = None


@dataclass(frozen=True, slots=True)
class ResendOutcome:
    """How a request to mail one address its confirmation again ended.

    Attributes:
        status: `sent`, or why nothing was: the address already `confirmed`, it reported the
            org's email as spam (`complained`), the `cooldown` is running, the org's daily
            allowance is spent (`capped`), the provider refused it or failed (`failed`), or email is
            `unconfigured`.
        retry_after: Whole seconds until the cooldown ends, when it is running.
    """

    status: ResendStatus
    retry_after: int | None = None


@dataclass(frozen=True, slots=True)
class ConfirmationClaim:
    """What a confirmation link names.

    Attributes:
        org_id: The org whose sink named the address.
        address: The address confirming.
        secret: The link's secret, checked against the stored hash.
    """

    org_id: str
    address: str
    secret: str


def recipient_key(org_id: str, address: str) -> dict[str, str]:
    """Return the primary key of one org's confirmation record for an address.

    Args:
        org_id: The org.
        address: The address.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{RECIPIENT_PREFIX}{address}"}


def cap_key(org_id: str, day: date) -> dict[str, str]:
    """Return the primary key of one org's send counter for a UTC day.

    Args:
        org_id: The org.
        day: The UTC day.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{CAP_PREFIX}{day.isoformat()}"}


def hash_secret(secret: str) -> str:
    """Hash a link secret for storage.

    Args:
        secret: The secret.

    Returns:
        Its SHA-256, in hex.
    """
    return hashlib.sha256(secret.encode()).hexdigest()


def _b64url_encode(raw: bytes) -> str:
    """Encode bytes as unpadded base64url.

    Args:
        raw: The bytes.

    Returns:
        The text.
    """
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def issue_token(org_id: str, address: str) -> tuple[str, str]:
    """Issue a confirmation token for an address in an org.

    Args:
        org_id: The org.
        address: The address.

    Returns:
        The token for the link, `<base64url org and address>.<secret>`, and the secret's hash.
    """
    secret = secrets.token_urlsafe(SECRET_BYTES)
    subject = _b64url_encode(f"{org_id}\n{address}".encode())
    return f"{subject}.{secret}", hash_secret(secret)


def confirmation_link(api_url: str, token: str) -> str:
    """Build the link that opens the confirmation page with a token.

    The token goes in the fragment, which browsers never send to a server.

    Args:
        api_url: The public API origin.
        token: The token.

    Returns:
        The link.
    """
    return f"{api_url.rstrip('/')}{CONFIRMATION_PATH}#{token}"


def parse_token(token: str) -> ConfirmationClaim | None:
    """Read the org, address and secret a confirmation token names.

    Args:
        token: The token from the link.

    Returns:
        The claim, or None when the token is malformed.
    """
    subject, separator, secret = token.partition(".")
    if not separator or not subject or not secret:
        return None
    try:
        decoded = base64.urlsafe_b64decode(subject + "=" * (-len(subject) % 4)).decode()
    except ValueError:
        return None
    org_id, newline, address = decoded.partition("\n")
    if not newline or not org_id or not address:
        return None
    return ConfirmationClaim(org_id=org_id, address=address, secret=secret)


class ConfirmedRecipients(Protocol):
    """Answers which of an org's addresses have confirmed they want alert email."""

    def confirmed(self, org_id: str, addresses: Iterable[str]) -> frozenset[str]:
        """Pick the confirmed addresses.

        Args:
            org_id: The org.
            addresses: The candidate addresses.

        Returns:
            Those that have confirmed.
        """
        ...


class EmailSendCap(Protocol):
    """Spends an org's daily alert email allowance."""

    def take(self, org_id: str, count: int) -> bool:
        """Take `count` recipients from today's allowance, all or nothing.

        Args:
            org_id: The org.
            count: How many recipients the email goes to.

        Returns:
            True when the allowance covered them, False when sending would pass the cap.
        """
        ...


def _record_from_item(item: Mapping[str, Any]) -> RecipientRecord:
    """Read a confirmation record back from a table item.

    Args:
        item: The stored item.

    Returns:
        The record.
    """
    fields = {name: value for name, value in item.items() if name in RecipientRecord.model_fields}
    return RecipientRecord.model_validate(fields)


class EmailRecipientRepository(Repository):
    """Confirmation records and daily send counters, on the single table."""

    logical_name = TABLE

    def find(self, org_id: str, address: str) -> RecipientRecord | None:
        """Read the org's confirmation record for an address.

        Args:
            org_id: The org.
            address: The address.

        Returns:
            The record, or None when no confirmation was ever requested.
        """
        item = self.get(recipient_key(org_id, address), consistent=True)
        return _record_from_item(item) if item is not None else None

    def records_for(self, org_id: str, addresses: Iterable[str]) -> dict[str, RecipientRecord]:
        """Read the org's confirmation records for many addresses in batches.

        Args:
            org_id: The org.
            addresses: The addresses, repeats allowed.

        Returns:
            Each record by address; an address never mailed is absent.
        """
        keys = [recipient_key(org_id, address) for address in dict.fromkeys(addresses)]
        records = [_record_from_item(item) for item in self.batch_get(keys, consistent=True)]
        return {record.address: record for record in records}

    def confirmed(self, org_id: str, addresses: Iterable[str]) -> frozenset[str]:
        """Pick the addresses that have confirmed, one read each.

        Args:
            org_id: The org.
            addresses: The candidate addresses, at most a sink's recipient limit.

        Returns:
            Those that have confirmed.
        """
        found: set[str] = set()
        for address in addresses:
            record = self.find(org_id, address)
            if record is not None and record.status == "confirmed":
                found.add(address)
        return frozenset(found)

    def mark_sent(self, org_id: str, address: str, *, token_hash: str, sent_at: datetime) -> bool:
        """Store a fresh link for a pending address that may be mailed one now.

        The cooldown and the lack of a spam complaint are part of the write's condition, so
        concurrent requests mail once and a complaint reported meanwhile still stops the email.

        Args:
            org_id: The org.
            address: The address.
            token_hash: The new link's secret hash.
            sent_at: When the link is sent.

        Returns:
            True when stored, False when the address confirmed, complained or was mailed within
            the cooldown.
        """
        try:
            self.update(
                recipient_key(org_id, address),
                update_expression=(
                    "SET #address = :address, #status = :pending, #hash = :hash, #expires = :expires, #sent = :sent"
                ),
                expression_names={
                    "#address": "address",
                    "#status": "status",
                    "#hash": "token_hash",
                    "#expires": "token_expires_at",
                    "#sent": "last_sent_at",
                    "#reason": "unconfirmed_reason",
                },
                expression_values={
                    ":address": address,
                    ":pending": "pending",
                    ":hash": token_hash,
                    ":expires": _iso(sent_at + TOKEN_TTL),
                    ":sent": _iso(sent_at),
                    ":confirmed": "confirmed",
                    ":cooled": _iso(sent_at - RESEND_COOLDOWN),
                    ":complaint": "complaint",
                },
                condition=(
                    "attribute_not_exists(PK) OR "
                    "(#status <> :confirmed AND (attribute_not_exists(#sent) OR #sent <= :cooled) "
                    "AND (attribute_not_exists(#reason) OR #reason <> :complaint))"
                ),
            )
        except ConditionFailed:
            return False
        return True

    def mark_unsent(self, org_id: str, address: str, *, token_hash: str, previous: RecipientRecord | None) -> None:
        """Put back an address's earlier link and send time after its latest send was refused.

        A newer link, or a confirmation since, is left alone.

        Args:
            org_id: The org.
            address: The address.
            token_hash: The refused link's secret hash.
            previous: The record before that link was stored, None when there was none.
        """
        earlier = {
            "last_sent_at": previous.last_sent_at if previous is not None else None,
            "token_hash": previous.token_hash if previous is not None else None,
            "token_expires_at": previous.token_expires_at if previous is not None else None,
        }
        kept = {name: value for name, value in earlier.items() if value is not None}
        clauses = {
            "SET": ", ".join(f"#{name} = :{name}" for name in kept),
            "REMOVE": ", ".join(f"#{name}" for name in earlier if name not in kept),
        }
        try:
            self.update(
                recipient_key(org_id, address),
                update_expression=" ".join(f"{verb} {names}" for verb, names in clauses.items() if names),
                expression_names={"#status": "status"} | {f"#{name}": name for name in earlier},
                expression_values={":refused": token_hash, ":pending": "pending"}
                | {f":{name}": value for name, value in kept.items()},
                condition="#token_hash = :refused AND #status = :pending",
            )
        except ConditionFailed:
            return

    def confirm(self, org_id: str, address: str, *, token_hash: str, now: datetime) -> bool:
        """Confirm an address if the link's secret matches, is unused and has not expired.

        The conditional write that confirms also removes the hash, so a link works once even
        when two requests race.

        Args:
            org_id: The org.
            address: The address.
            token_hash: The hash of the link's secret.
            now: The current time.

        Returns:
            True when this link confirmed the address, False for an unknown, mismatched, used
            or expired link.
        """
        record = self.find(org_id, address)
        if record is None or record.token_hash is None:
            return False
        if not hmac.compare_digest(record.token_hash, token_hash):
            return False
        try:
            self.update(
                recipient_key(org_id, address),
                update_expression="SET #status = :confirmed, #at = :now REMOVE #hash, #expires",
                expression_names={
                    "#status": "status",
                    "#at": "confirmed_at",
                    "#hash": "token_hash",
                    "#expires": "token_expires_at",
                },
                expression_values={
                    ":confirmed": "confirmed",
                    ":pending": "pending",
                    ":now": _iso(now),
                    ":hash": token_hash,
                },
                condition="#status = :pending AND #hash = :hash AND #expires > :now",
            )
        except ConditionFailed:
            return False
        return True

    def take_quota(self, org_id: str, day: date, *, count: int, limit: int) -> bool:
        """Add `count` to the org's counter for a day unless that would pass `limit`.

        Args:
            org_id: The org.
            day: The UTC day.
            count: How many recipients to add.
            limit: The most recipients the day allows.

        Returns:
            True when added, False when the counter would pass the limit.
        """
        if count <= 0:
            return True
        if count > limit:
            return False
        expires = datetime.combine(day, time(), tzinfo=UTC) + CAP_RETENTION
        try:
            self.update(
                cap_key(org_id, day),
                update_expression="SET #expires = :expires ADD #sent :count",
                expression_names={"#sent": "sent", "#expires": "expires_at"},
                expression_values={":count": count, ":room": limit - count, ":expires": ttl_at(expires)},
                condition="attribute_not_exists(#sent) OR #sent <= :room",
            )
        except ConditionFailed:
            return False
        return True

    def sent_on(self, org_id: str, day: date) -> int:
        """Read how many recipients the org's email went to on a day.

        Args:
            org_id: The org.
            day: The UTC day.

        Returns:
            The count, zero when nothing was sent.
        """
        item = self.get(cap_key(org_id, day), consistent=True)
        return int(item.get("sent", 0)) if item is not None else 0


@dataclass(frozen=True, slots=True)
class DailyEmailCap:
    """The per-org daily alert email cap, counted in recipients per UTC day.

    Attributes:
        repository: Holds the counters.
        limit: The most recipients an org's email may reach in one UTC day.
        clock: The current time, which picks the day.
    """

    repository: EmailRecipientRepository
    limit: int
    clock: Callable[[], datetime] = field(default=_utc_now)

    def take(self, org_id: str, count: int) -> bool:
        """Take `count` recipients from today's allowance, all or nothing.

        Args:
            org_id: The org.
            count: How many recipients the email goes to.

        Returns:
            True when the allowance covered them, False when sending would pass the cap.
        """
        today = self.clock().astimezone(UTC).date()
        return self.repository.take_quota(org_id, today, count=count, limit=self.limit)


def render_confirmation_email(address: str, link: str) -> tuple[str, str]:
    """Render the plain-text and HTML bodies of a confirmation email.

    Args:
        address: The address asked to confirm.
        link: The confirmation link.

    Returns:
        The plain-text body and the HTML body.
    """
    days = TOKEN_TTL.days
    text = (
        f"A Watchlamp alert sink was set up to send alert email to {address}.\n\n"
        f"To receive those alerts, confirm within {days} days:\n{link}\n\n"
        "If you did not expect this, ignore this email. Nothing more is sent until you confirm.\n"
    )
    html = (
        "<!DOCTYPE html><html><body>"
        f"<p>A Watchlamp alert sink was set up to send alert email to {escape(address)}.</p>"
        f'<p>To receive those alerts, <a href="{escape(link)}">confirm this address</a> within {days} days.</p>'
        "<p>If you did not expect this, ignore this email. Nothing more is sent until you confirm.</p>"
        "</body></html>"
    )
    return text, html


@dataclass(frozen=True, slots=True)
class ConfirmationMailer:
    """Mails confirmation links to the addresses of a saved email sink that have not confirmed.

    Attributes:
        repository: Holds the confirmation records.
        sender: Sends the email.
        from_address: The verified From address, empty when none is configured.
        api_url: The public API origin the link points at, empty when none is configured.
        cap: The org's daily email allowance, which confirmations spend too.
        clock: The current time.
    """

    repository: EmailRecipientRepository
    sender: EmailSender
    from_address: str
    api_url: str
    cap: EmailSendCap
    clock: Callable[[], datetime] = field(default=_utc_now)

    def _refusal(self, record: RecipientRecord | None, now: datetime) -> ResendOutcome | None:
        """Decide whether an address may not be mailed a confirmation now.

        Args:
            record: The address's confirmation record, if any.
            now: The current time.

        Returns:
            Why not, or None when it has neither confirmed nor complained and is outside the
            cooldown.
        """
        if record is None:
            return None
        if record.status == "confirmed":
            return ResendOutcome("confirmed")
        if record.unconfirmed_reason == "complaint":
            return ResendOutcome("complained")
        if record.last_sent_at is None:
            return None
        remaining = datetime.fromisoformat(record.last_sent_at) + RESEND_COOLDOWN - now
        if remaining <= timedelta():
            return None
        return ResendOutcome("cooldown", retry_after=ceil(remaining.total_seconds()))

    def resend(self, org_id: str, address: str) -> ResendOutcome:
        """Mail one address a fresh confirmation link unless it confirmed, complained or was mailed recently.

        A failed send is logged without the address and still spends the org's daily allowance,
        which bounds retries. Only one the provider certainly refused puts back the earlier link
        and send time. After any other failure the email may have arrived, so its link stays
        valid and the cooldown runs.

        Args:
            org_id: The org whose sink names the address.
            address: The recipient.

        Returns:
            How it ended.
        """
        if not self.from_address or not self.api_url:
            _log.info("email confirmation not configured", extra={"org_id": org_id})
            return ResendOutcome("unconfigured")
        now = self.clock()
        record = self.repository.find(org_id, address)
        refusal = self._refusal(record, now)
        if refusal is not None:
            return refusal
        if not self.cap.take(org_id, 1):
            _log.warning("email confirmation dropped for cap", extra={"org_id": org_id})
            return ResendOutcome("capped")
        token, token_hash = issue_token(org_id, address)
        if not self.repository.mark_sent(org_id, address, token_hash=token_hash, sent_at=now):
            return self._refusal(self.repository.find(org_id, address), now) or ResendOutcome("failed")
        text, html = render_confirmation_email(address, confirmation_link(self.api_url, token))
        message = EmailMessage(
            org_id=org_id,
            sender=self.from_address,
            recipients=(address,),
            subject=CONFIRMATION_SUBJECT,
            text=text,
            html=html,
        )
        try:
            self.sender.send(message)
        except DeliveryError as error:
            _log.warning("email confirmation failed", extra={"org_id": org_id, "error": error.detail})
            if isinstance(error, PermanentDeliveryError | TransientRefusalError):
                self.repository.mark_unsent(org_id, address, token_hash=token_hash, previous=record)
            return ResendOutcome("failed")
        return ResendOutcome("sent")

    def request(self, org_id: str, addresses: Iterable[str]) -> list[str]:
        """Mail a confirmation link to each address that needs one, stopping at the daily cap.

        A send that fails is logged and left for the next save or resend.

        Args:
            org_id: The org whose sink names the addresses.
            addresses: The sink's recipients.

        Returns:
            The addresses mailed.
        """
        mailed: list[str] = []
        for address in addresses:
            outcome = self.resend(org_id, address)
            if outcome.status in {"capped", "unconfigured"}:
                break
            if outcome.status == "sent":
                mailed.append(address)
        return mailed


def email_recipient_repository(settings: Settings) -> EmailRecipientRepository:
    """Return the confirmation repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return EmailRecipientRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def daily_email_cap(settings: Settings, repository: EmailRecipientRepository | None = None) -> DailyEmailCap:
    """Return the daily email cap for the given settings.

    Args:
        settings: The settings naming the cap and the table.
        repository: The repository to count in, or None for one built from the settings.

    Returns:
        The cap.
    """
    return DailyEmailCap(repository or email_recipient_repository(settings), settings.alert_email_daily_cap)
