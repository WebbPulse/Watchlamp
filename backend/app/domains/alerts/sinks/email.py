"""The email sink: an alert email to a fixed list of recipients, sent through SES.

Email sends an incident's opening and its resolution. It has no secrets, and nothing it
sends can be edited later, so an update is skipped rather than sent as a fresh email.
Only recipients that confirmed they want alert email, and have not unsubscribed from the
org's alerts since, are sent to. Each gets a message of their own, carrying their own one-click
unsubscribe headers and link, and none is ever sent without them. Each send spends the
org's daily allowance; one the allowance cannot cover is dropped, not retried.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Final

from pydantic import Field, field_validator
from webbpulse.identity.crypto import MasterKeyUnavailable

from app.domains.alerts.email import render_alert_email
from app.domains.alerts.registry import (
    DeliveryResult,
    PermanentDeliveryError,
    SinkConfig,
    SinkPlugin,
    TransientDeliveryError,
)
from app.domains.alerts.ses import EmailMessage

if TYPE_CHECKING:
    from app.domains.alerts.email_confirmations import ConfirmedRecipients, EmailSendCap
    from app.domains.alerts.email_unsubscribes import EmailDeliveryLedger
    from app.domains.alerts.registry import Delivery, Sink, SinkDependencies
    from app.domains.alerts.ses import EmailSender
    from app.domains.alerts.unsubscribe_links import RecipientLinker

MAX_RECIPIENTS: Final = 20
DEDUP_HEADER: Final = "X-Watchlamp-Dedup-Key"
_ADDRESS_PATTERN: Final = re.compile(r"[^@\s<>,;\"]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+")


NO_UNSUBSCRIBE_LINK: Final = "no unsubscribe link can be built for alert email"

_log: Final = logging.getLogger(__name__)


@dataclass(slots=True)
class SendTally:
    """How one run through a delivery's messages went.

    Attributes:
        message_ids: The provider's id for each message sent.
        refusals: Why the provider refused each message it will never accept.
    """

    message_ids: list[str] = field(default_factory=list)
    refusals: list[PermanentDeliveryError] = field(default_factory=list)


def _change(delivery: Delivery) -> str:
    """Name the change a delivery carries, the same on every retry of it.

    Args:
        delivery: The event and the sink.

    Returns:
        The action and the incident's dedup key.
    """
    return f"{delivery.event.action}#{delivery.event.dedup_key}"


def _record_reached(delivery: Delivery, address: str, ledger: EmailDeliveryLedger) -> None:
    """Record that a recipient was mailed, logging a failed write.

    The mail is already sent, so a failed write must not fail the delivery and resend it.

    Args:
        delivery: The event and the sink.
        address: The recipient.
        ledger: Records who was reached.
    """
    sink = delivery.sink
    try:
        ledger.mark_reached(sink.org_id, sink.sink_id, _change(delivery), address)
    except Exception as error:  # noqa: BLE001
        _log.warning(
            "alert email sent but its recipient was not recorded",
            extra={"org_id": sink.org_id, "sink_id": sink.sink_id, "error": type(error).__name__},
        )


def validate_address(address: str) -> str:
    """Check that a recipient is one plain address that cannot inject a header.

    Args:
        address: The address as given.

    Returns:
        The address, stripped and with its domain lowercased.

    Raises:
        ValueError: When it is not a single plain address.
    """
    stripped = address.strip()
    if len(stripped) > 254 or _ADDRESS_PATTERN.fullmatch(stripped) is None:  # noqa: PLR2004
        msg = f"{stripped!r} is not an email address"
        raise ValueError(msg)
    local, domain = stripped.rsplit("@", 1)
    return f"{local}@{domain.lower()}"


class EmailSinkConfig(SinkConfig):
    """Where alert email goes.

    Attributes:
        recipients: The addresses each alert is sent to, without duplicates.
    """

    recipients: Annotated[list[str], Field(min_length=1, max_length=MAX_RECIPIENTS)]

    @field_validator("recipients")
    @classmethod
    def _valid_recipients(cls, value: list[str]) -> list[str]:
        """Validate and de-duplicate the recipients.

        Args:
            value: The addresses as given.

        Returns:
            The validated addresses, first occurrence kept.
        """
        return list(dict.fromkeys(validate_address(address) for address in value))


@dataclass(frozen=True, slots=True)
class Audience:
    """Who one delivery still goes to, and who it leaves out.

    Attributes:
        pending: The recipients to mail now, in configured order.
        reached: How many an earlier attempt already mailed.
        unconfirmed: How many never confirmed.
        unsubscribed: How many confirmed but left the org's alert email.
    """

    pending: tuple[str, ...]
    reached: int
    unconfirmed: int
    unsubscribed: int

    def left_out(self, rejected: int) -> str | None:
        """Describe the recipients that get no mail, by count and never by address.

        Args:
            rejected: How many the provider refused.

        Returns:
            The description, or None when nobody was left out.
        """
        counts = (("unconfirmed", self.unconfirmed), ("unsubscribed", self.unsubscribed), ("rejected", rejected))
        described = [f"{count} {reason}" for reason, count in counts if count]
        return f"{', '.join(described)} recipients left out" if described else None


class EmailSink:
    """Sends alert email through an `EmailSender`, one message per recipient.

    Each message carries its own recipient's unsubscribe link, so nobody can unsubscribe,
    or see, anyone else.
    """

    def __init__(  # noqa: PLR0913
        self,
        sender: EmailSender,
        from_address: str,
        *,
        recipients: ConfirmedRecipients | None,
        cap: EmailSendCap | None,
        links: RecipientLinker | None,
        ledger: EmailDeliveryLedger | None,
    ) -> None:
        """Bind the sink to what it sends with and what holds it back.

        Args:
            sender: Sends the email.
            from_address: The verified From address, empty when none is configured.
            recipients: Answers which recipients confirmed, None to treat none as confirmed.
            cap: The org's daily allowance, None to send nothing.
            links: Builds each recipient's unsubscribe links, None to send nothing yet.
            ledger: Answers who unsubscribed or was already reached, None to send nothing yet.
        """
        self._sender = sender
        self._from = from_address
        self._recipients = recipients
        self._cap = cap
        self._links = links
        self._ledger = ledger

    def _audience(self, delivery: Delivery, addresses: list[str], ledger: EmailDeliveryLedger) -> Audience:
        """Sort a sink's recipients into who to mail now and who to leave out.

        Args:
            delivery: The event and the sink.
            addresses: The configured recipients.
            ledger: Answers who unsubscribed or was already reached.

        Returns:
            The audience.
        """
        org_id, sink_id = delivery.sink.org_id, delivery.sink.sink_id
        confirmed = self._recipients.confirmed(org_id, addresses) if self._recipients is not None else frozenset()
        if not confirmed:
            return Audience(pending=(), reached=0, unconfirmed=len(addresses), unsubscribed=0)
        left = ledger.unsubscribed(org_id)
        subscribed = frozenset(address for address in confirmed if address.lower() not in left)
        reached = subscribed & ledger.reached(org_id, sink_id, _change(delivery))
        return Audience(
            pending=tuple(address for address in addresses if address in subscribed - reached),
            reached=len(reached),
            unconfirmed=len(addresses) - len(confirmed),
            unsubscribed=len(confirmed) - len(subscribed),
        )

    def _messages(self, delivery: Delivery, addresses: tuple[str, ...], linker: RecipientLinker) -> list[EmailMessage]:
        """Render one message per recipient, each with that recipient's unsubscribe links.

        Args:
            delivery: The event and the sink.
            addresses: The recipients.
            linker: Builds the links.

        Returns:
            The messages, in the same order.

        Raises:
            TransientDeliveryError: When the links cannot be built, so nothing is sent without one.
        """
        messages: list[EmailMessage] = []
        for address in addresses:
            try:
                links = linker.links(delivery.sink.org_id, delivery.sink.sink_id, address)
            except (MasterKeyUnavailable, ValueError):
                raise TransientDeliveryError(NO_UNSUBSCRIBE_LINK) from None
            rendered = render_alert_email(delivery.event, links.footer)
            messages.append(
                EmailMessage(
                    org_id=delivery.sink.org_id,
                    sender=self._from,
                    recipients=(address,),
                    subject=rendered.subject,
                    text=rendered.text,
                    html=rendered.html,
                    headers={DEDUP_HEADER: delivery.event.dedup_key, **links.headers},
                )
            )
        return messages

    def _send_all(self, delivery: Delivery, messages: list[EmailMessage], ledger: EmailDeliveryLedger) -> SendTally:
        """Send each message, recording each recipient reached so a retry skips them.

        A message the provider refuses does not hold back the others. A transient failure
        stops the run: it is the provider's trouble, and the retry picks up from there.

        Args:
            delivery: The event and the sink.
            messages: The messages.
            ledger: Records who was reached.

        Returns:
            What was sent and refused.
        """
        tally = SendTally()
        for message in messages:
            try:
                message_id = self._sender.send(message)
            except PermanentDeliveryError as error:
                tally.refusals.append(error)
                continue
            tally.message_ids.append(message_id)
            _record_reached(delivery, message.recipients[0], ledger)
        return tally

    def _deliver(self, delivery: Delivery) -> DeliveryResult:
        """Render and send the delivery's event to everyone it still goes to.

        Args:
            delivery: The event and the sink.

        Returns:
            The outcome, carrying the first message's provider id; `skipped` when nobody is
            left to send to, `dropped_for_cap` when the org's daily allowance is spent.

        Raises:
            TransientDeliveryError: When no From address or unsubscribe link is configured yet.
            PermanentDeliveryError: When the sink's configuration is not an email one, or the
                provider refused every message.
        """
        if not self._from:
            msg = "no alert From address is configured"
            raise TransientDeliveryError(msg)
        if self._links is None or self._ledger is None:
            raise TransientDeliveryError(NO_UNSUBSCRIBE_LINK)
        config = delivery.config
        if not isinstance(config, EmailSinkConfig):
            msg = "the sink's configuration is not an email configuration"
            raise PermanentDeliveryError(msg, disable_sink=True)
        audience = self._audience(delivery, config.recipients, self._ledger)
        if not audience.pending:
            if audience.reached:
                return DeliveryResult(status="delivered", detail=audience.left_out(0))
            detail = (
                "every confirmed recipient unsubscribed"
                if audience.unsubscribed
                else "no recipient has confirmed alert email"
            )
            return DeliveryResult(status="skipped", detail=detail)
        messages = self._messages(delivery, audience.pending, self._links)
        if self._cap is None or not self._cap.take(delivery.sink.org_id, len(messages)):
            return DeliveryResult(status="dropped_for_cap", detail="the org's daily alert email cap is reached")
        tally = self._send_all(delivery, messages, self._ledger)
        if tally.refusals and not tally.message_ids and not audience.reached:
            raise tally.refusals[0]
        external_id = next((message_id for message_id in tally.message_ids if message_id), None)
        return DeliveryResult(
            status="delivered", external_id=external_id, detail=audience.left_out(len(tally.refusals))
        )

    async def _send(self, delivery: Delivery) -> DeliveryResult:
        """Deliver off the event loop, since every step blocks on the network.

        Args:
            delivery: The event and the sink.

        Returns:
            The outcome.
        """
        return await asyncio.to_thread(self._deliver, delivery)

    async def trigger(self, delivery: Delivery) -> DeliveryResult:
        """Send the email that an incident opened.

        Args:
            delivery: The opening and the sink.

        Returns:
            The outcome.
        """
        return await self._send(delivery)

    async def update(self, delivery: Delivery) -> DeliveryResult:
        """Skip an update: email sends only openings and resolutions.

        Args:
            delivery: The change and the sink.

        Returns:
            A skipped outcome.
        """
        del delivery
        return DeliveryResult(status="skipped", detail="email sends no updates")

    async def resolve(self, delivery: Delivery) -> DeliveryResult:
        """Send the email that an incident resolved.

        Args:
            delivery: The resolution and the sink.

        Returns:
            The outcome.
        """
        return await self._send(delivery)


def _build(dependencies: SinkDependencies) -> Sink:
    """Build the email sink from the shared dependencies.

    Args:
        dependencies: The sender, From address, confirmations, send cap, links and ledger.

    Returns:
        The sink.
    """
    return EmailSink(
        dependencies.email_sender,
        dependencies.email_from,
        recipients=dependencies.email_recipients,
        cap=dependencies.email_cap,
        links=dependencies.email_links,
        ledger=dependencies.email_ledger,
    )


SINK: Final = SinkPlugin(type="email", config_model=EmailSinkConfig, build=_build)
