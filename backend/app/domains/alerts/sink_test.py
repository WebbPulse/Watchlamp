"""One clearly labelled test alert, sent through a single sink while the caller waits.

A test goes through the same plugin a real alert does, so it proves the same thing: the
email rules on confirmed recipients, unsubscribes and the daily cap all hold. It opens no
incident, writes no delivery record and never disables the sink. Every test of a sink
carries one fixed dedup key, so repeats collapse at the far end, and a sink type whose far
end keeps an alert open has it closed again straight away.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel
from webbpulse.dynamodb import ConditionFailed, Repository, ttl_at

from app.db import TABLE
from app.domains.alerts.models import TEST_DEDUP_PREFIX, AlertEvent
from app.domains.alerts.registry import Delivery, DeliveryError
from app.domains.incidents.repository import org_pk

if TYPE_CHECKING:
    from app.domains.alerts.email_unsubscribes import EmailDeliveryLedger
    from app.domains.alerts.models import AlertAction
    from app.domains.alerts.records import AlertSink
    from app.domains.alerts.registry import Sink, SinkConfig, SinkDependencies, SinkPlugin
    from app.settings import Settings

TEST_DEADLINE_S: Final = 10.0
"""The most one test may take, inside the API Lambda's 15s timeout."""
TESTS_PER_HOUR: Final = 5
ORG_TESTS_PER_HOUR: Final = 20
"""The most tests one org may send in a clock hour, whatever channels it sends them through."""
QUOTA_WINDOW: Final = timedelta(hours=1)
TEST_MONITOR_ID: Final = "test"
TEST_SOURCE: Final = "watchlamp"
TIMED_OUT: Final = "the channel did not answer in time, so the test may still arrive"
NOT_CLOSED: Final = "the test arrived but could not be closed, so close it by hand"

_SUMMARIES: Final[dict[AlertAction, str]] = {
    "trigger": "Test alert from Watchlamp. No monitor is down and nothing needs doing.",
    "resolve": "Test alert from Watchlamp is closed. No monitor was down.",
}


class SinkTestResult(BaseModel):
    """How a test alert ended.

    Attributes:
        status: Whether the channel accepted the test.
        detail: Why it failed, or what part of a delivered test was left out.
    """

    status: Literal["delivered", "failed"]
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class QuotaRefusal:
    """Why a test may not go ahead yet.

    Attributes:
        scope: Whether the sink or the whole org is out of tests.
        retry_after_s: The seconds until the next hour starts.
    """

    scope: Literal["sink", "org"]
    retry_after_s: int


@dataclass(frozen=True, slots=True)
class RepeatableLedger:
    """An email ledger that still honours unsubscribes but never counts a recipient as reached.

    Every test of a sink shares one dedup key, so the real ledger would leave out everyone the
    first test reached and report the second as delivered without sending it.

    Attributes:
        ledger: The ledger that knows who unsubscribed.
    """

    ledger: EmailDeliveryLedger

    def unsubscribed(self, org_id: str) -> frozenset[str]:
        """Read every address that unsubscribed from an org's alert email.

        Args:
            org_id: The org.

        Returns:
            The addresses, lowercased.
        """
        return self.ledger.unsubscribed(org_id)

    def reached(self, org_id: str, sink_id: str, change: str) -> frozenset[str]:
        """Answer that nobody was reached yet.

        Args:
            org_id: The org, unused.
            sink_id: The sink, unused.
            change: The change, unused.

        Returns:
            No addresses.
        """
        del org_id, sink_id, change
        return frozenset()

    def mark_reached(self, org_id: str, sink_id: str, change: str, address: str) -> None:
        """Record nothing, since a test is never retried.

        Args:
            org_id: The org, unused.
            sink_id: The sink, unused.
            change: The change, unused.
            address: The recipient, unused.
        """
        del org_id, sink_id, change, address


class SinkTestQuota(Repository):
    """Counts test alerts per clock hour, for each sink and for each org, on the single table.

    Both counts live in the org's own partition. The org's count names no sink, so deleting a
    sink and creating it again does not reset it.
    """

    logical_name = TABLE

    def take(self, org_id: str, sink_id: str, now: datetime) -> QuotaRefusal | None:
        """Spend one of a sink's tests and one of its org's tests for the current hour.

        The sink's count goes first, so asking again for a sink that is out of tests uses up
        none of the org's.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.
            now: The current UTC time.

        Returns:
            None when the test may go ahead, else which limit refused it and for how long.
        """
        hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        ends = hour + QUOTA_WINDOW
        retry_after_s = max(1, int((ends - now).total_seconds()))
        stamp = f"{hour:%Y-%m-%dT%H}"
        if not self._spend(org_id, f"TEST_ALERT#{sink_id}#{stamp}", TESTS_PER_HOUR, ends):
            return QuotaRefusal(scope="sink", retry_after_s=retry_after_s)
        if not self._spend(org_id, f"TEST_ALERT_ORG#{stamp}", ORG_TESTS_PER_HOUR, ends):
            return QuotaRefusal(scope="org", retry_after_s=retry_after_s)
        return None

    def _spend(self, org_id: str, sort_key: str, limit: int, ends: datetime) -> bool:
        """Add one to a counter in an org's partition unless it is at its limit.

        Args:
            org_id: The org whose partition holds the counter.
            sort_key: The counter's sort key.
            limit: The most the counter may reach.
            ends: When the counter's hour ends, after which it expires.

        Returns:
            Whether there was room.
        """
        try:
            self.update(
                {"PK": org_pk(org_id), "SK": sort_key},
                update_expression="SET #expires = :expires ADD #sent :one",
                expression_names={"#sent": "sent", "#expires": "expires_at"},
                expression_values={":one": 1, ":limit": limit, ":expires": ttl_at(ends)},
                condition="attribute_not_exists(#sent) OR #sent < :limit",
            )
        except ConditionFailed:
            return False
        return True


def sink_test_quota(settings: Settings) -> SinkTestQuota:
    """Return the test alert quota over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        The quota.
    """
    return SinkTestQuota(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def build_test_event(sink: AlertSink, action: AlertAction, now: datetime) -> AlertEvent:
    """Build the synthetic event a test sends, labelled so nobody takes it for an outage.

    Args:
        sink: The sink under test.
        action: `trigger` to send the test, `resolve` to close it.
        now: The current time.

    Returns:
        The event, under the sink's fixed test dedup key.
    """
    return AlertEvent(
        action=action,
        dedup_key=f"{TEST_DEDUP_PREFIX}{sink.sink_id}",
        severity="info",
        summary=_SUMMARIES[action],
        source=TEST_SOURCE,
        monitor_id=TEST_MONITOR_ID,
        org_id=sink.org_id,
        occurred_at=now,
        custom_details={"test": True},
    )


async def _close(sender: Sink, delivery: Delivery, deadline: float) -> str | None:
    """Close a delivered test at the far end.

    Args:
        sender: The sink.
        delivery: The resolution and the sink.
        deadline: When to give up, on the running loop's clock.

    Returns:
        None when it closed, else what the caller should know.
    """
    try:
        async with asyncio.timeout_at(deadline):
            await sender.resolve(delivery)
    except (DeliveryError, TimeoutError):
        return NOT_CLOSED
    return None


async def send_test_alert(
    plugin: SinkPlugin,
    dependencies: SinkDependencies,
    sink: AlertSink,
    config: SinkConfig,
    *,
    deadline_s: float = TEST_DEADLINE_S,
) -> SinkTestResult:
    """Send one test alert through a sink and report how it ended.

    Args:
        plugin: The sink type's plugin.
        dependencies: What the sink draws on.
        sink: The sink under test.
        config: Its configuration, secrets opened.
        deadline_s: The most the whole test may take.

    Returns:
        The outcome. A sink that sent nothing, such as an email sink with no confirmed
        recipient, counts as failed.
    """
    ledger = dependencies.email_ledger
    repeatable = replace(dependencies, email_ledger=None if ledger is None else RepeatableLedger(ledger))
    sender = plugin.build(repeatable)
    deadline = asyncio.get_running_loop().time() + deadline_s
    now = dependencies.clock()
    opening = Delivery(sink=sink, config=config, event=build_test_event(sink, "trigger", now))
    try:
        async with asyncio.timeout_at(deadline):
            result = await sender.trigger(opening)
    except DeliveryError as error:
        return SinkTestResult(status="failed", detail=error.detail)
    except TimeoutError:
        return SinkTestResult(status="failed", detail=TIMED_OUT)
    if result.status != "delivered":
        return SinkTestResult(status="failed", detail=result.detail)
    if not plugin.keeps_alerts_open:
        return SinkTestResult(status="delivered", detail=result.detail)
    closing = replace(opening, event=build_test_event(sink, "resolve", now), external_id=result.external_id)
    return SinkTestResult(status="delivered", detail=await _close(sender, closing, deadline) or result.detail)
