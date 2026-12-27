"""Who unsubscribed from an email sink, and who a delivery has already reached.

An unsubscribe belongs to one sink and one address and has no expiry. It is kept apart from
the org-wide confirmation record, so leaving one sink does not silence another, and saving
the sink again does not undo it. The first reason recorded stands.

Alert email goes out as one message per recipient, since each carries its own unsubscribe
link. When a delivery is retried part way, the recipients it already reached are read back
from here so they are not mailed twice; DynamoDB expires that list once SQS can no longer
hold the message.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal, Protocol

from boto3.dynamodb.conditions import Key
from webbpulse.dynamodb import ConditionFailed, Repository, now_iso, ttl_at

from app.db import TABLE
from app.domains.incidents.repository import org_pk

if TYPE_CHECKING:
    from app.settings import Settings

UnsubscribeReason = Literal["one_click", "link_page"]

UNSUBSCRIBE_PREFIX: Final = "EMAILUNSUB#"
REACHED_PREFIX: Final = "EMAILREACHED#"
REACHED_RETENTION: Final = timedelta(days=30)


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

    def unsubscribed(self, org_id: str, sink_id: str) -> frozenset[str]:
        """Read every address that unsubscribed from a sink.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.

        Returns:
            The addresses.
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
        """Record that an address unsubscribed from a sink, keeping any earlier record.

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
                expression_values={":address": address, ":sink": sink_id, ":reason": reason, ":now": now_iso()},
                condition="attribute_not_exists(PK)",
            )
        except ConditionFailed:
            return

    def unsubscribed(self, org_id: str, sink_id: str) -> frozenset[str]:
        """Read every address that unsubscribed from a sink.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.

        Returns:
            The addresses.
        """
        condition = Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(_sink_prefix(sink_id))
        pages = self.query_pages(condition, consistent=True)
        return frozenset(str(item["address"]) for item in self.iter_all(pages, reason="completeness-check"))

    def unsubscribed_by_sink(self, org_id: str) -> dict[str, frozenset[str]]:
        """Read every address that unsubscribed from any of an org's sinks.

        Args:
            org_id: The org.

        Returns:
            The addresses by sink id; a sink nobody left is absent.
        """
        condition = Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(UNSUBSCRIBE_PREFIX)
        left: dict[str, set[str]] = {}
        for item in self.iter_all(self.query_pages(condition, consistent=True), reason="completeness-check"):
            left.setdefault(str(item["sink_id"]), set()).add(str(item["address"]))
        return {sink_id: frozenset(addresses) for sink_id, addresses in left.items()}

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
