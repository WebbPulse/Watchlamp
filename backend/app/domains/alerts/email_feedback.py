"""Bounces and complaints about alert email: reading SES's events and acting on them.

SES publishes an event when a recipient's server refuses an email or the recipient reports
it as spam. A permanent bounce or a complaint takes the address back to unconfirmed in the
org that sent the email, with why and when. Confirmation is per org and address, so that
covers every sink in the org naming the address, and no other org's.

A bounce SES made up itself because the address is on the account's suppression list changes
nothing: every org shares that list, so another org's bounce may have put the address there.

The org comes from the `ORG_TAG` message tag each send carries. An address is matched
against the addresses the email was sent to, so one the org never mailed changes nothing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parseaddr
from typing import TYPE_CHECKING, Annotated, Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter
from webbpulse.dynamodb import ConditionFailed, Repository

from app.db import TABLE
from app.domains.alerts.email_confirmations import recipient_key
from app.domains.alerts.ses import ORG_TAG

if TYPE_CHECKING:
    from app.domains.alerts.records import UnconfirmedReason
    from app.settings import Settings

_log: Final = logging.getLogger(__name__)

NOT_SPAM: Final = "not-spam"
"""The complaint feedback type that says a message was wrongly filed as spam."""


ON_ACCOUNT_SUPPRESSION_LIST: Final = "OnAccountSuppressionList"
"""The bounce subtype of an email SES did not send because the account's suppression list holds the address."""


class _SesModel(BaseModel):
    """Part of an SES event: unknown fields are ignored, and errors omit the values, which hold addresses."""

    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)


class FeedbackRecipient(_SesModel):
    """One recipient a bounce or complaint names.

    Attributes:
        address: The address, possibly with a display name.
    """

    address: str = Field(alias="emailAddress", min_length=1)


class SentMail(_SesModel):
    """The email an event is about.

    Attributes:
        message_id: The SES message id.
        destination: The addresses it was sent to.
        tags: The message tags it was sent with, each with its values.
    """

    message_id: str = Field(alias="messageId", min_length=1)
    destination: tuple[str, ...] = Field(min_length=1)
    tags: dict[str, tuple[str, ...]] = Field(default_factory=dict)

    @property
    def org_id(self) -> str | None:
        """The org that sent the email, or None when it was sent without the org tag."""
        return next(iter(self.tags.get(ORG_TAG, ())), None)


class Bounce(_SesModel):
    """What a bounce event says.

    Attributes:
        type: `Permanent` for a hard bounce; the others may deliver later.
        sub_type: The cause SES gives, when it gives one.
        recipients: The addresses that bounced.
        timestamp: When the bounce was reported.
    """

    type: Literal["Permanent", "Transient", "Undetermined"] = Field(alias="bounceType")
    sub_type: str | None = Field(default=None, alias="bounceSubType")
    recipients: tuple[FeedbackRecipient, ...] = Field(alias="bouncedRecipients", min_length=1)
    timestamp: AwareDatetime


class Complaint(_SesModel):
    """What a complaint event says.

    Attributes:
        feedback_type: The kind of report, when the mailbox provider gives one.
        recipients: The addresses that may have complained.
        timestamp: When the complaint was reported.
    """

    feedback_type: str | None = Field(default=None, alias="complaintFeedbackType")
    recipients: tuple[FeedbackRecipient, ...] = Field(alias="complainedRecipients", min_length=1)
    timestamp: AwareDatetime


class BounceEvent(_SesModel):
    """An SES bounce event.

    Attributes:
        event_type: Always `Bounce`.
        mail: The email that bounced.
        bounce: The bounce.
    """

    event_type: Literal["Bounce"] = Field(alias="eventType")
    mail: SentMail
    bounce: Bounce


class ComplaintEvent(_SesModel):
    """An SES complaint event.

    Attributes:
        event_type: Always `Complaint`.
        mail: The email complained about.
        complaint: The complaint.
    """

    event_type: Literal["Complaint"] = Field(alias="eventType")
    mail: SentMail
    complaint: Complaint


FeedbackEvent = Annotated[BounceEvent | ComplaintEvent, Field(discriminator="event_type")]

_EVENT: Final[TypeAdapter[BounceEvent | ComplaintEvent]] = TypeAdapter(FeedbackEvent)


def parse_feedback(body: str) -> BounceEvent | ComplaintEvent:
    """Validate an SES event.

    Args:
        body: The event as JSON.

    Returns:
        The event.

    Raises:
        ValidationError: When it is not a bounce or complaint event; the error omits the values.
    """
    return _EVENT.validate_json(body)


@dataclass(frozen=True, slots=True)
class Removal:
    """Addresses to stop mailing until they confirm again.

    Attributes:
        reason: Why.
        reported_at: When the bounce or complaint was reported.
        addresses: The addresses, as the email was sent to them.
    """

    reason: UnconfirmedReason
    reported_at: datetime
    addresses: tuple[str, ...]


def _sent_to(mail: SentMail, reported: tuple[FeedbackRecipient, ...]) -> tuple[str, ...]:
    """Pick the addresses an email was sent to that a report names, ignoring case.

    Args:
        mail: The email.
        reported: The recipients the report names.

    Returns:
        The matching addresses as they were sent to, which is how sinks hold them.
    """
    named = {parseaddr(recipient.address)[1].casefold() for recipient in reported}
    return tuple(address for address in dict.fromkeys(mail.destination) if address.casefold() in named)


def removal_for(event: BounceEvent | ComplaintEvent) -> Removal | None:
    """Decide which addresses an event takes off alert email.

    Args:
        event: The event.

    Returns:
        The removal, or None for a bounce that may deliver later, an email the account's
        suppression list stopped, or a report that the email is not spam.
    """
    if isinstance(event, BounceEvent):
        if event.bounce.type != "Permanent" or event.bounce.sub_type == ON_ACCOUNT_SUPPRESSION_LIST:
            return None
        return Removal("bounce", event.bounce.timestamp, _sent_to(event.mail, event.bounce.recipients))
    if event.complaint.feedback_type == NOT_SPAM:
        return None
    return Removal("complaint", event.complaint.timestamp, _sent_to(event.mail, event.complaint.recipients))


class EmailFeedbackRepository(Repository):
    """Takes confirmation back from an org's addresses, on the single table."""

    logical_name = TABLE

    def unconfirm(self, org_id: str, address: str, *, reason: UnconfirmedReason, reported_at: datetime) -> bool:
        """Mark an address unconfirmed in one org, with why and when, and void its latest link.

        A report older than the address's latest confirmation or confirmation email is
        ignored, so an event delivered late or twice never undoes a newer confirmation. A
        bounce never replaces a complaint, which would let the address be mailed again.

        Args:
            org_id: The org.
            address: The address.
            reason: Why.
            reported_at: When the bounce or complaint was reported.

        Returns:
            True when marked, False when the org holds no such address, the report is stale or a
            bounce follows a complaint.
        """
        at = reported_at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        try:
            self.update(
                recipient_key(org_id, address),
                update_expression=(
                    "SET #status = :pending, #reason = :reason, #at = :at REMOVE #hash, #expires, #confirmed"
                ),
                expression_names={
                    "#status": "status",
                    "#reason": "unconfirmed_reason",
                    "#at": "unconfirmed_at",
                    "#hash": "token_hash",
                    "#expires": "token_expires_at",
                    "#confirmed": "confirmed_at",
                    "#sent": "last_sent_at",
                },
                expression_values={":pending": "pending", ":reason": reason, ":at": at, ":complaint": "complaint"},
                condition=(
                    "attribute_exists(PK) AND (attribute_not_exists(#confirmed) OR #confirmed <= :at) "
                    "AND (attribute_not_exists(#sent) OR #sent <= :at) "
                    "AND (:reason = :complaint OR attribute_not_exists(#reason) OR #reason <> :complaint)"
                ),
            )
        except ConditionFailed:
            return False
        return True


def apply_feedback(event: BounceEvent | ComplaintEvent, repository: EmailFeedbackRepository) -> int:
    """Unconfirm the addresses an event takes off alert email, in the org that sent it.

    Args:
        event: The event.
        repository: Holds the confirmation records.

    Returns:
        How many addresses were unconfirmed.
    """
    message_id = event.mail.message_id
    removal = removal_for(event)
    if removal is None:
        _log.info("email feedback needs no action", extra={"ses_message_id": message_id})
        return 0
    org_id = event.mail.org_id
    if org_id is None:
        _log.warning("email feedback names no org", extra={"ses_message_id": message_id, "reason": removal.reason})
        return 0
    removed = sum(
        repository.unconfirm(org_id, address, reason=removal.reason, reported_at=removal.reported_at)
        for address in removal.addresses
    )
    _log.info(
        "email recipients unconfirmed",
        extra={"org_id": org_id, "ses_message_id": message_id, "reason": removal.reason, "removed": removed},
    )
    return removed


def email_feedback_repository(settings: Settings) -> EmailFeedbackRepository:
    """Return the feedback repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return EmailFeedbackRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
