"""Org-keyed storage for monitors on the single table.

Every key this repository builds starts with the org's partition, `ORG#<org>`, so a read
or write can only ever reach the org it was given. Beside the monitors the partition holds
a counter of them, which a create and a delete move in the same transaction as the monitor
itself, so the plan's quota holds under concurrent writes.

A monitor's check is stored with every header value redacted, and each value is stored
sealed beside it, so no header value is ever written to the table in plaintext.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import ConditionFailed, Repository, TransactionCanceled
from webbpulse.identity.crypto import SealedSecret
from webbpulse.listing import ListTotal

from app.db import TABLE
from app.domains.checks.models import CheckConfig, CheckResult
from app.domains.incidents.repository import monitor_state_key
from app.domains.monitors.models import Monitor, StoredMonitor
from app.domains.monitors.plans import Plan, parse_plan

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.settings import Settings

MONITOR_PREFIX: Final = "MON#"
COUNTER_SK: Final = "COUNTER#MON"
PLAN_SK: Final = "PLAN"
COUNT_ATTRIBUTE: Final = "monitor_count"
CHECK_ATTRIBUTE: Final = "check_json"
SEALED_HEADERS_ATTRIBUTE: Final = "sealed_headers"
SEALED_VALUE_PREFIX: Final = "value"
INTEGER_ATTRIBUTES: Final = ("interval_s", "threshold", "consecutive_failures", "version")
"""Numeric attributes DynamoDB hands back as `Decimal`, read back as integers."""
LAST_CHECK_ATTRIBUTES: Final = ("last_checked_at", "last_outcome", "last_response_ms")
"""The latest check's attributes, which only the check engine sets and a write carries over."""
LAST_CHECK_FORMAT: Final = "%Y-%m-%dT%H:%M:%S.%fZ"
"""Fixed-width UTC, so stored check times compare in the order they ran."""


def last_check_time(checked_at: datetime) -> str:
    """Render when a check ran as the fixed-width UTC string the monitor stores.

    Args:
        checked_at: When the check ran, timezone-aware.

    Returns:
        The time in UTC with microseconds, ending in `Z`.
    """
    return checked_at.astimezone(UTC).strftime(LAST_CHECK_FORMAT)


class MonitorQuotaExceededError(Exception):
    """Creating a monitor would take the org past its plan's monitor count."""


class MonitorConflictError(Exception):
    """A write lost a race: the monitor changed or vanished since the caller read it."""


def org_pk(org_id: str) -> str:
    """Return the partition key holding one org's items.

    Args:
        org_id: The org.

    Returns:
        The partition key.
    """
    return f"ORG#{org_id}"


def monitor_key(org_id: str, monitor_id: str) -> dict[str, str]:
    """Return the primary key of one monitor.

    Args:
        org_id: The org that owns it.
        monitor_id: The monitor.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{MONITOR_PREFIX}{monitor_id}"}


def _to_item(monitor: Monitor, sealed_headers: Mapping[str, SealedSecret]) -> dict[str, Any]:
    """Render a monitor and its sealed header values as a table item.

    The check is stored as JSON so its free-form assertion values keep their exact types,
    and with its header values redacted, whatever the monitor carries.

    Args:
        monitor: The monitor.
        sealed_headers: The sealed value of each custom header, by name.

    Returns:
        The item, keyed under the monitor's org.
    """
    item: dict[str, Any] = monitor.model_dump(mode="json", exclude={"check", "shard_id", *LAST_CHECK_ATTRIBUTES})
    item.update(monitor_key(monitor.org_id, monitor.monitor_id))
    item[CHECK_ATTRIBUTE] = monitor.redacted().check.model_dump_json()
    if sealed_headers:
        item[SEALED_HEADERS_ATTRIBUTE] = {
            name: sealed.to_fields(SEALED_VALUE_PREFIX) for name, sealed in sealed_headers.items()
        }
    if monitor.shard_id is not None:
        item["shard_id"] = monitor.shard_id
    item.update(_last_check_fields(monitor))
    return item


def _last_check_fields(monitor: Monitor) -> dict[str, str | int]:
    """Return the latest check's attributes a monitor carries, leaving out the unset ones.

    Args:
        monitor: The monitor.

    Returns:
        Each set last-check attribute by name, empty before the first check.
    """
    fields: dict[str, str | int] = {}
    if monitor.last_checked_at is not None:
        fields["last_checked_at"] = monitor.last_checked_at
    if monitor.last_outcome is not None:
        fields["last_outcome"] = monitor.last_outcome
    if monitor.last_response_ms is not None:
        fields["last_response_ms"] = monitor.last_response_ms
    return fields


def _sealed_headers(item: Mapping[str, Any]) -> dict[str, SealedSecret]:
    """Read the sealed header values back from a table item.

    Args:
        item: The stored item.

    Returns:
        Each complete sealed value, by header name.
    """
    stored: object = item.get(SEALED_HEADERS_ATTRIBUTE)
    if not isinstance(stored, dict):
        return {}
    sealed: dict[str, SealedSecret] = {}
    for name, fields in stored.items():
        value = SealedSecret.from_fields(fields, SEALED_VALUE_PREFIX) if isinstance(fields, dict) else None
        if value is not None:
            sealed[str(name)] = value
    return sealed


def _from_item(item: Mapping[str, Any]) -> StoredMonitor:
    """Read a monitor and its sealed header values back from a table item.

    Args:
        item: The stored item.

    Returns:
        The stored monitor, its header values redacted.
    """
    fields = {name: value for name, value in item.items() if name in Monitor.model_fields}
    for name in INTEGER_ATTRIBUTES:
        fields[name] = int(item[name])
    if "last_response_ms" in item:
        fields["last_response_ms"] = int(item["last_response_ms"])
    fields["check"] = CheckConfig.model_validate_json(str(item[CHECK_ATTRIBUTE]))
    fields.setdefault("shard_id", None)
    return StoredMonitor(monitor=Monitor.model_validate(fields).redacted(), sealed_headers=_sealed_headers(item))


class MonitorRepository(Repository):
    """Monitors, their per-org counter and the org's plan, on the single table."""

    logical_name = TABLE

    def plan(self, org_id: str) -> Plan:
        """Return the org's plan, the default where billing has recorded none.

        Args:
            org_id: The org.

        Returns:
            The plan.
        """
        item = self.get({"PK": org_pk(org_id), "SK": PLAN_SK})
        return parse_plan(item.get("plan") if item is not None else None)

    def set_plan(self, org_id: str, plan: Plan) -> None:
        """Record the org's plan.

        Args:
            org_id: The org.
            plan: The plan it is on.
        """
        self.put({"PK": org_pk(org_id), "SK": PLAN_SK, "plan": plan})

    def monitor_count(self, org_id: str) -> int:
        """Return how many monitors the org holds, by its counter.

        Args:
            org_id: The org.

        Returns:
            The count, zero for an org that never created one.
        """
        item = self.get({"PK": org_pk(org_id), "SK": COUNTER_SK}, consistent=True)
        return int(item.get(COUNT_ATTRIBUTE, 0)) if item is not None else 0

    def find(self, org_id: str, monitor_id: str) -> StoredMonitor | None:
        """Read one of the org's monitors with its sealed header values.

        Args:
            org_id: The org.
            monitor_id: The monitor.

        Returns:
            The stored monitor, or None when the org holds no monitor by that id.
        """
        item = self.get(monitor_key(org_id, monitor_id), consistent=True)
        return _from_item(item) if item is not None else None

    def all_for(self, org_id: str) -> list[Monitor]:
        """Read every monitor the org holds, a number its plan caps.

        Args:
            org_id: The org.

        Returns:
            The monitors, their header values redacted, oldest first.
        """
        pages = self.query_pages(
            Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(MONITOR_PREFIX), page_size=None, consistent=True
        )
        return [_from_item(item).monitor for item in self.iter_all(pages, reason="completeness-check")]

    def total(self, org_id: str) -> ListTotal:
        """Count the org's monitors exactly, from the counter a create and a delete move.

        Args:
            org_id: The org.

        Returns:
            The exact count, read with one `GetItem`.
        """
        return ListTotal.exact(self.monitor_count(org_id))

    def record_last_check(self, org_id: str, monitor_id: str, result: CheckResult) -> bool:
        """Record a check as the monitor's latest, unless a later one is already recorded.

        One conditional `UpdateItem` on the monitor's own item, so a list reads it with the
        monitor and stays one query per page. The condition keeps a deleted monitor deleted
        and keeps a late or redelivered result from replacing a newer one.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            result: The check that ran.

        Returns:
            True when the check was recorded, False when the monitor is gone or already
            carries a later check.
        """
        try:
            self.update(
                monitor_key(org_id, monitor_id),
                update_expression="SET last_checked_at = :at, last_outcome = :outcome, last_response_ms = :ms",
                expression_values={
                    ":at": last_check_time(result.checked_at),
                    ":outcome": result.outcome,
                    ":ms": max(0, round(result.latency_ms)),
                },
                condition="attribute_exists(PK) AND (attribute_not_exists(last_checked_at) OR last_checked_at < :at)",
            )
        except ConditionFailed:
            return False
        return True

    def create(self, monitor: Monitor, sealed_headers: Mapping[str, SealedSecret], *, max_monitors: int) -> None:
        """Store a new monitor and count it, refusing one past the quota.

        Args:
            monitor: The monitor to store.
            sealed_headers: The sealed value of each custom header, by name.
            max_monitors: The most monitors the org's plan allows.

        Raises:
            MonitorQuotaExceededError: When the org already holds `max_monitors`.
            MonitorConflictError: When a monitor with that id already exists.
        """
        counter_key = {"PK": org_pk(monitor.org_id), "SK": COUNTER_SK}
        actions = [
            self.put_action(_to_item(monitor, sealed_headers), condition="attribute_not_exists(PK)"),
            self.update_action(
                counter_key,
                update_expression="ADD #count :one",
                expression_names={"#count": COUNT_ATTRIBUTE},
                expression_values={":one": 1, ":limit": max_monitors},
                condition="attribute_not_exists(#count) OR #count < :limit",
            ),
        ]
        try:
            self.transact_write(actions)
        except TransactionCanceled as error:
            codes = [reason.get("Code") for reason in error.reasons]
            if len(codes) > 1 and codes[1] == "ConditionalCheckFailed":
                raise MonitorQuotaExceededError from error
            if codes and codes[0] == "ConditionalCheckFailed":
                raise MonitorConflictError from error
            raise

    def replace(self, monitor: Monitor, sealed_headers: Mapping[str, SealedSecret], *, expected_version: int) -> None:
        """Overwrite a monitor only if it still carries the version the caller read.

        Args:
            monitor: The monitor's new state, carrying its next version.
            sealed_headers: The sealed value of each custom header, by name.
            expected_version: The version the caller's change was based on.

        Raises:
            MonitorConflictError: When the stored version differs or the monitor is gone.
        """
        try:
            self.put(_to_item(monitor, sealed_headers), condition=Attr("version").eq(expected_version))
        except ConditionFailed as error:
            raise MonitorConflictError from error

    def remove(self, org_id: str, monitor_id: str) -> bool:
        """Delete one of the org's monitors with its recorded health, and uncount it.

        One transaction, so a deleted monitor leaves no health item behind. A check already in
        flight may still store one, which nothing reads once the monitor is gone.

        Args:
            org_id: The org.
            monitor_id: The monitor.

        Returns:
            True when the monitor existed and was deleted, False when it was absent.
        """
        actions = [
            self.delete_action(monitor_key(org_id, monitor_id), condition="attribute_exists(PK)"),
            self.update_action(
                {"PK": org_pk(org_id), "SK": COUNTER_SK},
                update_expression="ADD #count :minus",
                expression_names={"#count": COUNT_ATTRIBUTE},
                expression_values={":minus": -1},
            ),
            self.delete_action(monitor_state_key(org_id, monitor_id)),
        ]
        try:
            self.transact_write(actions)
        except TransactionCanceled as error:
            if error.conditional_check_failed:
                return False
            raise
        return True


def monitor_repository(settings: Settings) -> MonitorRepository:
    """Return the monitor repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return MonitorRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
