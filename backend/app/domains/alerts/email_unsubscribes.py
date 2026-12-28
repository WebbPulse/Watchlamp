"""Who unsubscribed from an org's alert email, and who a delivery has already reached.

An unsubscribe is recorded against the sink whose email carried the link, and stops the org's
alert email to that address from every sink, including ones made later. It has no expiry and
is kept apart from the confirmation record, so saving a sink does not undo it. Only the
recipient can, through a resubscribe link. Addresses are compared without regard to case, so
respelling one does not reach someone who left. The first reason recorded stands.

Alert email goes out as one message per recipient, since each carries its own unsubscribe
link. When a delivery is retried part way, the recipients it already reached are read back
from here so they are not mailed twice; DynamoDB expires that list once SQS can no longer
hold the message.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal, Protocol

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import ConditionFailed, Repository, ttl_at

from app.db import TABLE
from app.domains.incidents.repository import org_pk

if TYPE_CHECKING:
    from app.settings import Settings

UnsubscribeReason = Literal["one_click", "link_page"]

UNSUBSCRIBE_PREFIX: Final = "EMAILUNSUB#"
REACHED_PREFIX: Final = "EMAILREACHED#"
REACHED_RETENTION: Final = timedelta(days=30)
RESUBSCRIBE_MAIL_COOLDOWN: Final = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class UnsubscribeRecord:
    """One address's unsubscribe through one sink.

    Attributes:
        address: The address.
        sink_id: The sink whose link it used.
        unsubscribed_at: When, as a UTC timestamp that sorts as text.
    """

    address: str
    sink_id: str
    unsubscribed_at: str


def timestamp(moment: datetime) -> str:
    """Render a time the way unsubscribes store it.

    Args:
        moment: An aware datetime.

    Returns:
        The timestamp, such as `2026-12-09T07:04:24.000000Z`, fine enough that leaving again
        never repeats one.
    """
    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _sink_prefix(sink_id: str) -> str:
    """Return the sort key prefix of every unsubscribe from one sink.

    Args:
        sink_id: The sink.

    Returns:
        The prefix.
    """
    return f"{UNSUBSCRIBE_PREFIX}{sink_id}#"


def unsubscribe_item_key(org_id: str, sink_id: str, address: str) -> dict[str, str]:
    """Return the primary key of one address's unsubscribe from one sink.

    Args:
        org_id: The org that owns the sink.
        sink_id: The sink.
        address: The address.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{_sink_prefix(sink_id)}{address}"}


def _reached_key(org_id: str, sink_id: str, change: str) -> dict[str, str]:
    """Return the primary key of the recipients one change already reached.

    Args:
        org_id: The org that owns the sink.
        sink_id: The sink.
        change: The change, unique within the sink.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{REACHED_PREFIX}{sink_id}#{change}"}


class EmailDeliveryLedger(Protocol):
    """Answers who must not be mailed: those who unsubscribed and those already reached."""

    def unsubscribed(self, org_id: str) -> frozenset[str]:
        """Read every address that unsubscribed from an org's alert email.

        Args:
            org_id: The org.

        Returns:
            The addresses, lowercased.
        """
        ...

    def reached(self, org_id: str, sink_id: str, change: str) -> frozenset[str]:
        """Read the recipients an earlier attempt at a change reached.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.
            change: The change, unique within the sink.

        Returns:
            The addresses.
        """
        ...

    def mark_reached(self, org_id: str, sink_id: str, change: str, address: str) -> None:
        """Record that a change reached a recipient.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.
            change: The change, unique within the sink.
            address: The recipient.
        """
        ...


class EmailUnsubscribeRepository(Repository):
    """Unsubscribes and reached recipients, on the single table."""

    logical_name = TABLE

    def unsubscribe(self, org_id: str, sink_id: str, address: str, reason: UnsubscribeReason) -> None:
        """Record that an address unsubscribed through a sink's link, keeping any earlier record.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.
            address: The address.
            reason: How it unsubscribed.
        """
        try:
            self.update(
                unsubscribe_item_key(org_id, sink_id, address),
                update_expression="SET #address = :address, #sink = :sink, #reason = :reason, #at = :now",
                expression_names={
                    "#address": "address",
                    "#sink": "sink_id",
                    "#reason": "reason",
                    "#at": "unsubscribed_at",
                },
                expression_values={
                    ":address": address,
                    ":sink": sink_id,
                    ":reason": reason,
                    ":now": timestamp(datetime.now(UTC)),
                },
                condition="attribute_not_exists(PK)",
            )
        except ConditionFailed:
            return

    def records(self, org_id: str) -> list[UnsubscribeRecord]:
        """Read every unsubscribe from an org's alert email.

        Args:
            org_id: The org.

        Returns:
            The unsubscribes, oldest first.
        """
        condition = Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(UNSUBSCRIBE_PREFIX)
        pages = self.query_pages(condition, consistent=True)
        found = [
            UnsubscribeRecord(
                address=str(item["address"]),
                sink_id=str(item["sink_id"]),
                unsubscribed_at=str(item["unsubscribed_at"]),
            )
            for item in self.iter_all(pages, reason="completeness-check")
        ]
        return sorted(found, key=lambda record: (record.unsubscribed_at, record.sink_id, record.address))

    def unsubscribed(self, org_id: str) -> frozenset[str]:
        """Read every address that unsubscribed from an org's alert email.

        Args:
            org_id: The org.

        Returns:
            The addresses, lowercased.
        """
        return frozenset(record.address.lower() for record in self.records(org_id))

    def records_of(self, org_id: str, address: str) -> list[UnsubscribeRecord]:
        """Read one address's unsubscribes from an org's alert email.

        Args:
            org_id: The org.
            address: The address, in any case.

        Returns:
            The unsubscribes, oldest first, empty when it never left.
        """
        return [record for record in self.records(org_id) if record.address.lower() == address.lower()]

    def resubscribe(self, org_id: str, address: str, *, left_at: str, issued_at: str) -> bool:
        """Undo an address's unsubscribes, if they are the ones a resubscribe token was issued for.

        The oldest goes last, so a call that stops part way can be repeated, and its deletion
        spends the token. An unsubscribe recorded while this runs is left in place and still
        stops the email.

        Args:
            org_id: The org.
            address: The address.
            left_at: When the token says the address first unsubscribed.
            issued_at: When the token was issued.

        Returns:
            True when undone, False when the address is not unsubscribed, or left again since.
        """
        records = self.records_of(org_id, address)
        if not records or records[0].unsubscribed_at != left_at or records[-1].unsubscribed_at > issued_at:
            return False
        try:
            for record in reversed(records):
                self.delete(
                    unsubscribe_item_key(org_id, record.sink_id, record.address),
                    condition=Attr("unsubscribed_at").eq(record.unsubscribed_at),
                )
        except ConditionFailed:
            return False
        return True

    def claim_resubscribe_mail(self, org_id: str, oldest: UnsubscribeRecord, now: datetime) -> bool:
        """Claim the one resubscribe email an unsubscribed address may be sent per cooldown.

        Args:
            org_id: The org.
            oldest: The address's oldest unsubscribe, which holds the cooldown.
            now: The current time.

        Returns:
            True when claimed, False within the cooldown or when the unsubscribe is gone.
        """
        try:
            self.update(
                unsubscribe_item_key(org_id, oldest.sink_id, oldest.address),
                update_expression="SET #mailed = :now",
                expression_names={"#mailed": "resubscribe_mailed_at"},
                expression_values={":now": timestamp(now), ":cooled": timestamp(now - RESUBSCRIBE_MAIL_COOLDOWN)},
                condition="attribute_exists(PK) AND (attribute_not_exists(#mailed) OR #mailed <= :cooled)",
            )
        except ConditionFailed:
            return False
        return True

    def reached(self, org_id: str, sink_id: str, change: str) -> frozenset[str]:
        """Read the recipients an earlier attempt at a change reached.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.
            change: The change, unique within the sink.

        Returns:
            The addresses.
        """
        item = self.get(_reached_key(org_id, sink_id, change), consistent=True)
        return frozenset(str(address) for address in item.get("addresses", ())) if item is not None else frozenset()

    def mark_reached(self, org_id: str, sink_id: str, change: str, address: str) -> None:
        """Record that a change reached a recipient.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.
            change: The change, unique within the sink.
            address: The recipient.
        """
        self.update(
            _reached_key(org_id, sink_id, change),
            update_expression="SET #expires = :expires ADD #addresses :address",
            expression_names={"#expires": "expires_at", "#addresses": "addresses"},
            expression_values={":expires": ttl_at(datetime.now(UTC) + REACHED_RETENTION), ":address": {address}},
        )


def email_unsubscribe_repository(settings: Settings) -> EmailUnsubscribeRepository:
    """Return the unsubscribe repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return EmailUnsubscribeRepository(
        prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url
    )
