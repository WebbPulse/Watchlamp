"""Mailing an unsubscribed address the link that lets it opt back in.

Only the holder of an unsubscribe link can ask for one, and it goes to the address that link
was issued to, never to whoever asked. Receiving it is what proves the mailbox still wants
the alerts, so an old forwarded alert email cannot restart them. The owner of a sink has no
way to send it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from typing import TYPE_CHECKING, Final

from app.domains.alerts.registry import DeliveryError
from app.domains.alerts.ses import EmailMessage
from app.unsubscribe_redaction import UNSUBSCRIBE_PATH

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.domains.alerts.email_confirmations import EmailRecipientRepository, EmailSendCap
    from app.domains.alerts.email_unsubscribes import EmailUnsubscribeRepository, UnsubscribeRecord
    from app.domains.alerts.ses import EmailSender

_log: Final = logging.getLogger(__name__)

RESUBSCRIBE_SUBJECT: Final = "[Watchlamp] Get alert email again"


def _utc_now() -> datetime:
    """Return the current UTC time.

    Returns:
        The time.
    """
    return datetime.now(UTC)


def render_resubscribe_email(address: str, link: str) -> tuple[str, str]:
    """Render the plain-text and HTML bodies of the email that offers to opt back in.

    Args:
        address: The unsubscribed address.
        link: The link that opens the opt-in page.

    Returns:
        The plain-text body and the HTML body.
    """
    asked = f"{address} is unsubscribed from an organization's Watchlamp alerts, and a link to get them again"
    ignore = "If you did not ask for this, ignore this email. You stay unsubscribed."
    text = f"{asked} was requested.\n\nTo get those alerts again, open this link within one hour:\n{link}\n\n{ignore}\n"
    html = (
        "<!DOCTYPE html><html><body>"
        f"<p>{escape(asked)} was requested.</p>"
        f'<p>To get those alerts again, <a href="{escape(link)}">open this link</a> within one hour.</p>'
        f"<p>{ignore}</p>"
        "</body></html>"
    )
    return text, html


@dataclass(frozen=True, slots=True)
class ResubscribeMailer:
    """Mails an unsubscribed address its opt-in link.

    Attributes:
        unsubscribes: Holds the unsubscribes and when each was last mailed a link.
        recipients: Holds the confirmation records, which say who bounced or reported spam.
        sender: Sends the email.
        from_address: The verified From address, empty when none is configured.
        api_url: The public API origin the link points at, empty when none is configured.
        cap: The org's daily email allowance, which these emails spend too.
        clock: The current time.
    """

    unsubscribes: EmailUnsubscribeRepository
    recipients: EmailRecipientRepository
    sender: EmailSender
    from_address: str
    api_url: str
    cap: EmailSendCap
    clock: Callable[[], datetime] = field(default=_utc_now)

    def send(self, org_id: str, address: str, oldest: UnsubscribeRecord, token: str) -> bool:
        """Mail the link unless the address bounced, reported spam or was mailed one within the cooldown.

        The cooldown is claimed before the allowance is spent, so repeated requests cannot use
        up the org's daily email. A failed send is logged without the address and leaves the
        cooldown running.

        Args:
            org_id: The org the address unsubscribed from.
            address: The address.
            oldest: Its oldest unsubscribe in the org, which holds the cooldown.
            token: The resubscribe token.

        Returns:
            Whether the email was sent.
        """
        if not self.from_address or not self.api_url:
            _log.info("resubscribe email not configured", extra={"org_id": org_id})
            return False
        record = self.recipients.find(org_id, address)
        if record is not None and record.status == "pending" and record.unconfirmed_reason is not None:
            return False
        if not self.unsubscribes.claim_resubscribe_mail(org_id, oldest, self.clock()):
            return False
        if not self.cap.take(org_id, 1):
            _log.warning("resubscribe email dropped for cap", extra={"org_id": org_id})
            return False
        text, html = render_resubscribe_email(address, f"{self.api_url.rstrip('/')}{UNSUBSCRIBE_PATH}#{token}")
        message = EmailMessage(
            org_id=org_id,
            sender=self.from_address,
            recipients=(address,),
            subject=RESUBSCRIBE_SUBJECT,
            text=text,
            html=html,
        )
        try:
            self.sender.send(message)
        except DeliveryError as error:
            _log.warning("resubscribe email failed", extra={"org_id": org_id, "error": error.detail})
            return False
        return True
