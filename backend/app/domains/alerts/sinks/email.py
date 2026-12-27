"""The email sink: an alert email to a fixed list of recipients, sent through SES.

Email sends an incident's opening and its resolution. It has no secrets, and nothing it
sends can be edited later, so an update is skipped rather than sent as a fresh email.
Only recipients that confirmed they want alert email are sent to, and each send spends the
org's daily allowance; one the allowance cannot cover is dropped, not retried.
"""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Annotated, Final

from pydantic import Field, field_validator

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
    from app.domains.alerts.registry import Delivery, Sink, SinkDependencies
    from app.domains.alerts.ses import EmailSender

MAX_RECIPIENTS: Final = 20
DEDUP_HEADER: Final = "X-Watchlamp-Dedup-Key"
_ADDRESS_PATTERN: Final = re.compile(r"[^@\s<>,;\"]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+")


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


class EmailSink:
    """Sends alert email through an `EmailSender`."""

    def __init__(
        self,
        sender: EmailSender,
        from_address: str,
        *,
        recipients: ConfirmedRecipients | None,
        cap: EmailSendCap | None,
    ) -> None:
        """Bind the sink to its sender, From address, confirmations and send cap.

        Args:
            sender: Sends the email.
            from_address: The verified From address, empty when none is configured.
            recipients: Answers which recipients confirmed, None to treat none as confirmed.
            cap: The org's daily allowance, None to send nothing.
        """
        self._sender = sender
        self._from = from_address
        self._recipients = recipients
        self._cap = cap

    def _confirmed(self, org_id: str, addresses: list[str]) -> tuple[str, ...]:
        """Keep the recipients that confirmed, in configured order.

        Args:
            org_id: The org that owns the sink.
            addresses: The configured recipients.

        Returns:
            The confirmed recipients.
        """
        if self._recipients is None:
            return ()
        confirmed = self._recipients.confirmed(org_id, addresses)
        return tuple(address for address in addresses if address in confirmed)

    def _within_cap(self, org_id: str, count: int) -> bool:
        """Spend the org's allowance on `count` recipients.

        Args:
            org_id: The org that owns the sink.
            count: How many recipients the email goes to.

        Returns:
            True when the allowance covered them.
        """
        return self._cap is not None and self._cap.take(org_id, count)

    async def _send(self, delivery: Delivery) -> DeliveryResult:
        """Render and send the delivery's event.

        Args:
            delivery: The event and the sink.

        Returns:
            The outcome, carrying the provider's message id; `skipped` when no recipient
            confirmed, `dropped_for_cap` when the org's daily allowance is spent.

        Raises:
            TransientDeliveryError: When no From address is configured yet.
            PermanentDeliveryError: When the sink's configuration is not an email one.
        """
        if not self._from:
            msg = "no alert From address is configured"
            raise TransientDeliveryError(msg)
        config = delivery.config
        if not isinstance(config, EmailSinkConfig):
            msg = "the sink's configuration is not an email configuration"
            raise PermanentDeliveryError(msg, disable_sink=True)
        org_id = delivery.sink.org_id
        recipients = await asyncio.to_thread(self._confirmed, org_id, config.recipients)
        if not recipients:
            return DeliveryResult(status="skipped", detail="no recipient has confirmed alert email")
        if not await asyncio.to_thread(self._within_cap, org_id, len(recipients)):
            return DeliveryResult(status="dropped_for_cap", detail="the org's daily alert email cap is reached")
        rendered = render_alert_email(delivery.event)
        message = EmailMessage(
            org_id=org_id,
            sender=self._from,
            recipients=recipients,
            subject=rendered.subject,
            text=rendered.text,
            html=rendered.html,
            headers={DEDUP_HEADER: delivery.event.dedup_key},
        )
        message_id = await asyncio.to_thread(self._sender.send, message)
        unconfirmed = len(config.recipients) - len(recipients)
        detail = f"{unconfirmed} unconfirmed recipients left out" if unconfirmed else None
        return DeliveryResult(status="delivered", external_id=message_id or None, detail=detail)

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
        dependencies: The sender, From address, confirmations and send cap.

    Returns:
        The sink.
    """
    return EmailSink(
        dependencies.email_sender,
        dependencies.email_from,
        recipients=dependencies.email_recipients,
        cap=dependencies.email_cap,
    )


SINK: Final = SinkPlugin(type="email", config_model=EmailSinkConfig, build=_build)
