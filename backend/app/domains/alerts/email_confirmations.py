"""Email recipient confirmation and the per-org daily alert email cap.

An address receives Watchlamp alert email only after it confirms, through a link mailed
when a sink naming it is saved. Confirmation is per org and address, so one confirmation
covers every sink in the org that names the address. The link carries a random secret
whose SHA-256 alone is stored; it stays valid for `TOKEN_TTL` and a fresh one is mailed at
most once per `RESEND_COOLDOWN`.

Every email Watchlamp sends for an org, confirmations included, counts each recipient
against the org's daily cap. The counter is one item per org and UTC day, incremented under
a condition, so concurrent senders cannot overshoot it, and DynamoDB expires it afterwards.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from html import escape
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict
from webbpulse.dynamodb import ConditionFailed, Repository, ttl_at

from app.db import TABLE
from app.domains.alerts.registry import DeliveryError
from app.domains.alerts.ses import EmailMessage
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

RecipientStatus = Literal["pending", "confirmed"]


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

    Attributes:
        address: The address, as sink configurations normalize it.
        status: `pending` until the link is followed, then `confirmed`.
        token_hash: The SHA-256 of the latest link's secret.
        token_expires_at: When the latest link stops confirming a pending address.
        last_sent_at: When the latest confirmation email was sent.
        confirmed_at: When the address confirmed, if it has.
    """

    model_config = ConfigDict(frozen=True)

    address: str
    status: RecipientStatus
    token_hash: str | None = None
    token_expires_at: str | None = None
    last_sent_at: str | None = None
    confirmed_at: str | None = None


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
    except (binascii.Error, UnicodeDecodeError):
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
        """Store a fresh link for a pending address, never touching a confirmed one.

        Args:
            org_id: The org.
            address: The address.
            token_hash: The new link's secret hash.
            sent_at: When the link is sent.

        Returns:
            True when stored, False when the address confirmed in the meantime.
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
                },
                expression_values={
                    ":address": address,
                    ":pending": "pending",
                    ":hash": token_hash,
                    ":expires": _iso(sent_at + TOKEN_TTL),
                    ":sent": _iso(sent_at),
                    ":confirmed": "confirmed",
                },
                condition="attribute_not_exists(PK) OR #status <> :confirmed",
            )
        except ConditionFailed:
            return False
        return True

    def confirm(self, org_id: str, address: str, *, token_hash: str, now: datetime) -> bool:
        """Confirm an address if the link's secret matches and has not expired.

        Following a link again after the address confirmed succeeds without a change.

        Args:
            org_id: The org.
            address: The address.
            token_hash: The hash of the link's secret.
            now: The current time.

        Returns:
            True when the address is now confirmed, False for an unknown, mismatched or
            expired link.
        """
        record = self.find(org_id, address)
        if record is None or record.token_hash is None:
            return False
        if not hmac.compare_digest(record.token_hash, token_hash):
            return False
        if record.status == "confirmed":
            return True
        try:
            self.update(
                recipient_key(org_id, address),
                update_expression="SET #status = :confirmed, #at = :now",
                expression_names={
                    "#status": "status",
                    "#at": "confirmed_at",
                    "#hash": "token_hash",
                    "#expires": "token_expires_at",
                },
                expression_values={":confirmed": "confirmed", ":now": _iso(now), ":hash": token_hash},
                condition="#hash = :hash AND #expires > :now",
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

    def _due(self, record: RecipientRecord | None, now: datetime) -> bool:
        """Decide whether an address needs a confirmation email now.

        Args:
            record: The address's confirmation record, if any.
            now: The current time.

        Returns:
            True when it has not confirmed and was not mailed within the cooldown.
        """
        if record is None or record.last_sent_at is None:
            return True
        if record.status == "confirmed":
            return False
        return record.last_sent_at <= _iso(now - RESEND_COOLDOWN)

    def request(self, org_id: str, addresses: Iterable[str]) -> list[str]:
        """Mail a confirmation link to each address that needs one.

        A send that fails is logged and left for the next save after the cooldown.

        Args:
            org_id: The org whose sink names the addresses.
            addresses: The sink's recipients.

        Returns:
            The addresses mailed.
        """
        if not self.from_address or not self.api_url:
            _log.info("email confirmation not configured", extra={"org_id": org_id})
            return []
        mailed: list[str] = []
        for address in addresses:
            now = self.clock()
            if not self._due(self.repository.find(org_id, address), now):
                continue
            if not self.cap.take(org_id, 1):
                _log.warning("email confirmation dropped for cap", extra={"org_id": org_id})
                break
            token, token_hash = issue_token(org_id, address)
            if not self.repository.mark_sent(org_id, address, token_hash=token_hash, sent_at=now):
                continue
            text, html = render_confirmation_email(address, f"{self.api_url.rstrip('/')}{CONFIRMATION_PATH}/{token}")
            message = EmailMessage(
                sender=self.from_address, recipients=(address,), subject=CONFIRMATION_SUBJECT, text=text, html=html
            )
            try:
                self.sender.send(message)
            except DeliveryError as error:
                _log.warning("email confirmation failed", extra={"org_id": org_id, "error": error.detail})
                continue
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
