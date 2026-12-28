"""The mail the identity issuer sends: verification links, reset links and account notices.

It goes through the same SES identity and configuration set as alert email, from the address
Terraform names in `IDENTITY_EMAIL_FROM`. An environment that names none still serves every
email route, so the route manifest and the OpenAPI document are the same everywhere, but each
send is refused before it reaches a provider.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from webbpulse.identity.email import EmailSender, EmailSendFailed, RecipientNotAllowed, build_email_sender

from app.domains.identity.addresses import is_reserved_address

if TYPE_CHECKING:
    from mypy_boto3_sesv2 import SESV2Client
    from webbpulse.identity import IdentitySettings
    from webbpulse.identity.email import EmailMessage


class LazySesClient:
    """An SES v2 client built on the first send, so mounting the routes loads no AWS client."""

    def __init__(self) -> None:
        """Start with no client."""
        self._client: SESV2Client | None = None
        self._lock = threading.Lock()

    def send_email(self, **kwargs: Any) -> Any:  # noqa: ANN401
        """Send one message through SES v2.

        Args:
            **kwargs: The `SendEmail` request the identity package built.

        Returns:
            The SES response.
        """
        with self._lock:
            if self._client is None:
                import boto3  # noqa: PLC0415

                self._client = boto3.client("sesv2")
            client = self._client
        return client.send_email(**kwargs)


class DisabledEmailSender(EmailSender):
    """Refuses every send, for an environment with no from address."""

    def send(self, message: EmailMessage) -> str:
        """Refuse the message.

        Args:
            message: The message, which goes nowhere.

        Raises:
            EmailSendFailed: Always.
        """
        _ = message
        msg = "This environment sends no identity email."
        raise EmailSendFailed(msg)


class DeliverableEmailSender(EmailSender):
    """Drops mail to reserved domains, whose certain bounces would count against the SES account.

    The e2e and isolation accounts sit on those domains, and anyone may ask for a reset link
    for any address.
    """

    def __init__(self, sender: EmailSender) -> None:
        """Wrap a sender.

        Args:
            sender: Sends the mail that is let through.
        """
        self._sender = sender

    def send(self, message: EmailMessage) -> str:
        """Send the message unless no mailbox can exist at its address.

        Args:
            message: The message.

        Returns:
            The provider's message id.

        Raises:
            RecipientNotAllowed: When the address is on a reserved domain.
        """
        if is_reserved_address(message.to):
            msg = "No mailbox can exist on a reserved domain."
            raise RecipientNotAllowed(msg)
        return self._sender.send(message)


def identity_email_sender(settings: IdentitySettings) -> EmailSender:
    """Build the issuer's email sender for this deployment.

    Args:
        settings: The identity settings naming the from address and configuration set.

    Returns:
        The SES sender behind the reserved domain check, or one that refuses every send when
        no from address is set.
    """
    sender = build_email_sender(settings, client=LazySesClient())
    return DisabledEmailSender() if sender is None else DeliverableEmailSender(sender)
