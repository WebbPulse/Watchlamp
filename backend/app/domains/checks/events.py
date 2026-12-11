"""Check events on the product bus: one per stored result and one per stored state change.

The engine publishes `check.completed` for each result the first time it is stored, and
`check.state_changed` once the transaction that moves a monitor's health or degraded flag
lands. That transaction is conditioned on the state version it read, so of two writers racing
on one result only the winner publishes, and a redelivered result is dropped as a duplicate
before anything is written: each change is published once. A failed put is logged and
dropped: the result and state are already stored, and a shard never stops over the bus.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypedDict

from app.events import event_publisher

if TYPE_CHECKING:
    from datetime import datetime

    from app.domains.checks.results import StoredCheckResult
    from app.domains.incidents.models import MonitorHealth, MonitorState
    from app.events import EventPublisher
    from app.settings import Settings

logger = logging.getLogger(__name__)

CheckEventType = Literal["check.completed", "check.state_changed"]


class CheckCompletedDetail(TypedDict):
    """The `detail` of a `check.completed` event.

    Attributes:
        org_id: The monitor's org.
        monitor_id: The monitor.
        outcome: What the check found.
        status_code: The final response's status, None when none arrived.
        latency_ms: How long the check took.
        error_kind: Why it failed, None when it passed.
        region: The region it ran from.
        is_confirmation: True for a second-region confirmation.
        in_maintenance: True when a maintenance window covered the monitor.
        checked_at: When it ran, ISO 8601.
    """

    org_id: str
    monitor_id: str
    outcome: str
    status_code: int | None
    latency_ms: float
    error_kind: str | None
    region: str
    is_confirmation: bool
    in_maintenance: bool
    checked_at: str


class CheckStateChangedDetail(TypedDict):
    """The `detail` of a `check.state_changed` event.

    Attributes:
        org_id: The monitor's org.
        monitor_id: The monitor.
        previous_health: Its health before the change.
        health: Its health after the change.
        previous_degraded: Whether it was degraded before the change.
        degraded: Whether it is degraded after the change.
        incident_id: The incident open for it after the change, if any.
        changed_at: When the check that changed it ran, ISO 8601.
    """

    org_id: str
    monitor_id: str
    previous_health: MonitorHealth
    health: MonitorHealth
    previous_degraded: bool
    degraded: bool
    incident_id: str | None
    changed_at: str


@dataclass(frozen=True, slots=True)
class StateChange:
    """A monitor state change the engine stored.

    Attributes:
        before: The state the transition started from.
        after: The state it stored.
        changed_at: When the check that changed it ran.
    """

    before: MonitorState
    after: MonitorState
    changed_at: datetime

    @staticmethod
    def between(before: MonitorState, after: MonitorState, changed_at: datetime) -> StateChange | None:
        """Return the change between two states, if their health or degraded flag differ.

        Args:
            before: The stored state.
            after: The state after the transition.
            changed_at: When the check ran.

        Returns:
            The change, or None when neither the health nor the degraded flag moved.
        """
        if (before.health, before.degraded) == (after.health, after.degraded):
            return None
        return StateChange(before=before, after=after, changed_at=changed_at)


def completed_detail(org_id: str, stored: StoredCheckResult) -> CheckCompletedDetail:
    """Build the event detail for a stored result.

    Args:
        org_id: The monitor's org.
        stored: The result as stored.

    Returns:
        The detail.
    """
    result = stored.result
    return {
        "org_id": org_id,
        "monitor_id": stored.monitor_id,
        "outcome": result.outcome,
        "status_code": result.status_code,
        "latency_ms": result.latency_ms,
        "error_kind": result.error_kind,
        "region": result.region,
        "is_confirmation": stored.is_confirmation,
        "in_maintenance": stored.in_maintenance,
        "checked_at": result.checked_at.isoformat(),
    }


def state_changed_detail(change: StateChange) -> CheckStateChangedDetail:
    """Build the event detail for a stored state change.

    Args:
        change: The change.

    Returns:
        The detail.
    """
    after = change.after
    return {
        "org_id": after.org_id,
        "monitor_id": after.monitor_id,
        "previous_health": change.before.health,
        "health": after.health,
        "previous_degraded": change.before.degraded,
        "degraded": after.degraded,
        "incident_id": after.open_incident.incident_id if after.open_incident is not None else None,
        "changed_at": change.changed_at.isoformat(),
    }


class CheckEvents:
    """Publishes check results and monitor state changes to the bus without ever raising."""

    def __init__(self, publisher: EventPublisher) -> None:
        """Bind to a bus publisher.

        Args:
            publisher: Where events go.
        """
        self._publisher = publisher

    def completed(self, org_id: str, stored: StoredCheckResult) -> None:
        """Publish one stored result, logging rather than raising a failure.

        Args:
            org_id: The monitor's org.
            stored: The result as stored.
        """
        try:
            self._publisher.publish("check.completed", completed_detail(org_id, stored))
        except Exception:
            logger.exception("cannot publish check.completed for monitor %s", stored.monitor_id)

    def state_changed(self, change: StateChange) -> None:
        """Publish one stored state change, logging rather than raising a failure.

        Args:
            change: The change.
        """
        try:
            self._publisher.publish("check.state_changed", state_changed_detail(change))
        except Exception:
            logger.exception("cannot publish check.state_changed for monitor %s", change.after.monitor_id)


def check_events(settings: Settings) -> CheckEvents:
    """Return the check event publisher for the given settings.

    Args:
        settings: The settings naming the bus.

    Returns:
        The publisher over the product bus, or one that drops events where none is named.
    """
    return CheckEvents(event_publisher(settings))
