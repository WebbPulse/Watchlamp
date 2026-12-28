"""The mail the identity issuer sends: verification links, reset links and account notices.

It goes through the same SES identity and configuration set as alert email, from the address
Terraform names in `IDENTITY_EMAIL_FROM`. An environment that names none still serves every
email route, so the route manifest and the OpenAPI document are the same everywhere, but each
send is refused before it reaches a provider.

Each address is capped by the package's `EmailSendCap`, counted on the `rate-limits` table the
route limits already use. The route limits count requests per route, and are off on
staging; the cap counts mail across every route and applies everywhere. A capped send is
skipped in silence, so the caller's answer is the same as for an address with no account.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, Final

from webbpulse.email_cap import EmailCapLimits, EmailCapPolicy, EmailSendCap
from webbpulse.identity.email import (
    CappedEmailSender,
    EmailSender,
    EmailSendFailed,
    RecipientNotAllowed,
    build_email_sender,
)

from app.domains.identity.addresses import is_reserved_address

if TYPE_CHECKING:
    from mypy_boto3_sesv2 import SESV2Client
    from webbpulse.identity import IdentitySettings
    from webbpulse.identity.email import EmailMessage

    from app.settings import Settings

EMAIL_CAP_WINDOW_SECONDS: Final = 3_600
"""The length of one per-address counting window."""

REQUESTED_MAIL_PER_ADDRESS: Final = 5
"""Emails anyone can cause by naming an address, such as links, it may receive per window."""

ACCOUNT_NOTICES_PER_ADDRESS: Final = 20
"""Notices of a completed account change one address may receive per window."""

ACCOUNT_NOTICE_PURPOSES: Final[frozenset[str]] = frozenset({"password_changed", "email_changed"})
"""The `purpose` tags counted as notices, apart from requested mail.

A flood of link requests therefore cannot use up the allowance that tells an owner their
password changed. Every other purpose counts as requested mail, a new one included.
"""

EMAIL_CAP_POLICY: Final = EmailCapPolicy(
    standard=EmailCapLimits(
        per_recipient=REQUESTED_MAIL_PER_ADDRESS,
        per_recipient_window_seconds=EMAIL_CAP_WINDOW_SECONDS,
    ),
    transactional=EmailCapLimits(
        per_recipient=ACCOUNT_NOTICES_PER_ADDRESS,
        per_recipient_window_seconds=EMAIL_CAP_WINDOW_SECONDS,
    ),
)
"""The limits every identity email is checked against."""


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


def capped_email_sender(sender: EmailSender, settings: Settings) -> CappedEmailSender:
    """Put a sender behind the per-address cap.

    Args:
        sender: Sends the mail that is within the cap.
        settings: The application settings naming the table prefix and endpoint.

    Returns:
        A sender that skips a message once its address is at the limit.
    """
    cap = EmailSendCap(
        EMAIL_CAP_POLICY,
        prefix=settings.dynamodb_table_prefix,
        endpoint_url=settings.dynamodb_endpoint_url,
    )
    return CappedEmailSender(sender, cap, transactional_purposes=ACCOUNT_NOTICE_PURPOSES)


def identity_email_sender(identity_settings: IdentitySettings, settings: Settings) -> EmailSender:
    """Build the issuer's email sender for this deployment.

    Args:
        identity_settings: The identity settings naming the from address and configuration set.
        settings: The application settings naming the table the cap counts in.

    Returns:
        The SES sender behind the per-address cap and the reserved domain check, or one that
        refuses every send when no from address is set.
    """
    sender = build_email_sender(identity_settings, client=LazySesClient())
    if sender is None:
        return DisabledEmailSender()
    return DeliverableEmailSender(capped_email_sender(sender, settings))
