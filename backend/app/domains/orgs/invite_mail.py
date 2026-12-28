"""Emails an invite's link to the address invited.

The link carries a random secret whose SHA-256 alone is stored, in the URL fragment, which
browsers never send to a server. No response or log carries it. An org may email one address
at most once per `MAIL_COOLDOWN`, however many invites it creates and revokes, and every send
spends the org's daily email allowance.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Final

from app.domains.alerts.registry import DeliveryError, PermanentDeliveryError
from app.domains.alerts.ses import EmailMessage, TransientRefusalError
from app.domains.orgs.refusals import OrgRefusalError, Refusal

if TYPE_CHECKING:
    from datetime import datetime

    from app.domains.alerts.email_confirmations import EmailSendCap
    from app.domains.alerts.ses import EmailSender
    from app.domains.orgs.repository import OrgRepository

INVITE_TTL: Final = timedelta(days=7)
"""How long an invite's link works."""

MAIL_COOLDOWN: Final = timedelta(hours=1)
"""How long an org waits before emailing the same address again."""

ACCEPT_PATH: Final = "/invites/accept"
"""The dashboard page an invite's link opens."""

INVITE_SUBJECT: Final = "You are invited to a Watchlamp organization"

_log: Final = logging.getLogger(__name__)


def render_invite_email(inviter: str, address: str, link: str) -> tuple[str, str]:
    """Render the plain-text and HTML bodies of an invite email.

    Args:
        inviter: The address of the owner inviting.
        address: The address invited.
        link: The accept link.

    Returns:
        The plain-text body and the HTML body.
    """
    days = INVITE_TTL.days
    text = (
        f"{inviter} invited {address} to join their organization on Watchlamp.\n\n"
        f"To join, sign in as {address} and accept within {days} days:\n{link}\n\n"
        "If you did not expect this, ignore this email.\n"
    )
    html = (
        "<!DOCTYPE html><html><body>"
        f"<p>{escape(inviter)} invited {escape(address)} to join their organization on Watchlamp.</p>"
        f'<p>To join, sign in as {escape(address)} and <a href="{escape(link)}">accept the invite</a> '
        f"within {days} days.</p>"
        "<p>If you did not expect this, ignore this email.</p>"
        "</body></html>"
    )
    return text, html


@dataclass(frozen=True, slots=True)
class InviteMailer:
    """Sends invite links, within the per-address wait and the org's daily allowance.

    Attributes:
        repository: Holds the per-address waits.
        sender: Sends the email.
        from_address: The verified From address, empty when none is configured.
        dashboard_url: The dashboard origin the link points at, empty when none is configured.
        cap: The org's daily email allowance.
    """

    repository: OrgRepository
    sender: EmailSender
    from_address: str
    dashboard_url: str
    cap: EmailSendCap

    def reserve(self, org_id: str, address: str, *, now: datetime) -> None:
        """Claim the right to email an address one invite now.

        Args:
            org_id: The org.
            address: The address.
            now: The current time.

        Raises:
            OrgRefusalError: `EMAIL_UNAVAILABLE` when email is not configured, `RESEND_COOLDOWN`
                when the org emailed the address recently, `EMAIL_CAP_REACHED` when the org has
                no allowance left today.
        """
        if not self.from_address or not self.dashboard_url:
            raise OrgRefusalError(Refusal.EMAIL_UNAVAILABLE)
        wait = self.repository.start_mail_cooldown(org_id, address, now=now, until=now + MAIL_COOLDOWN)
        if wait is not None:
            raise OrgRefusalError(Refusal.RESEND_COOLDOWN, retry_after=wait)
        if not self.cap.take(org_id, 1):
            self.repository.clear_mail_cooldown(org_id, address)
            raise OrgRefusalError(Refusal.EMAIL_CAP_REACHED)

    def send(self, org_id: str, address: str, *, inviter: str, token: str) -> bool:
        """Email a reserved invite link.

        Only a send the provider certainly refused ends the wait early. After any other
        failure the email may have arrived.

        Args:
            org_id: The org.
            address: The address.
            inviter: The address of the owner inviting.
            token: The link's token.

        Returns:
            True when the provider took it.
        """
        link = f"{self.dashboard_url.rstrip('/')}{ACCEPT_PATH}#{token}"
        text, html = render_invite_email(inviter, address, link)
        message = EmailMessage(
            org_id=org_id,
            sender=self.from_address,
            recipients=(address,),
            subject=INVITE_SUBJECT,
            text=text,
            html=html,
        )
        try:
            self.sender.send(message)
        except DeliveryError as error:
            _log.warning("invite email failed", extra={"org_id": org_id, "error": error.detail})
            if isinstance(error, PermanentDeliveryError | TransientRefusalError):
                self.repository.clear_mail_cooldown(org_id, address)
            return False
        return True
