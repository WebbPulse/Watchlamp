"""Where incident openings and resolutions go once they are stored.

The engine and the incidents router hand every `OpenIncident` and `ResolveIncident` to an
`IncidentDispatcher`. The real sinks (Standupless, Linear, webhook, email) implement it in
their own tickets; until then the no-op dispatcher is the default, and the in-memory one
records what would have been sent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol

from app.domains.alerts.models import AlertEvent
from app.domains.incidents.models import OpenIncident, ResolveIncident
from app.domains.incidents.records import MANUAL_DEDUP_SEGMENT

if TYPE_CHECKING:
    from app.domains.alerts.models import AlertAction

ALERT_SOURCE: Final = "watchlamp"


@dataclass(frozen=True, slots=True)
class IncidentDispatch:
    """One incident change, with the org and monitor the effect itself does not carry.

    Attributes:
        org_id: The owning org.
        monitor_id: The monitor a detected incident belongs to, None for a manual one.
        effect: The opening or resolution.
    """

    org_id: str
    monitor_id: str | None
    effect: OpenIncident | ResolveIncident


class IncidentDispatcher(Protocol):
    """Delivers incident changes to the alert sinks."""

    def dispatch(self, change: IncidentDispatch) -> None:
        """Deliver one incident change.

        Args:
            change: The change, already stored.
        """
        ...


class NoopDispatcher:
    """Delivers nothing, until the alert sinks exist."""

    def dispatch(self, change: IncidentDispatch) -> None:
        """Drop the change.

        Args:
            change: The change.
        """
        del change


class InMemoryDispatcher:
    """Records every change it is given, in order.

    Attributes:
        sent: The changes dispatched so far.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[IncidentDispatch] = []

    def dispatch(self, change: IncidentDispatch) -> None:
        """Record the change.

        Args:
            change: The change.
        """
        self.sent.append(change)


def to_alert_event(change: IncidentDispatch) -> AlertEvent:
    """Render an incident change as the sink-neutral event every payload builder takes.

    Args:
        change: The change.

    Returns:
        A `trigger` for an opening and a `resolve` for a resolution, keyed by the incident's
        `dedup_key` so the two pair up in every sink.
    """
    effect = change.effect
    action: AlertAction
    if isinstance(effect, OpenIncident):
        action, occurred_at = "trigger", effect.started_at
    else:
        action, occurred_at = "resolve", effect.resolved_at
    return AlertEvent(
        action=action,
        dedup_key=effect.dedup_key,
        severity=effect.severity,
        summary=effect.summary,
        source=ALERT_SOURCE,
        monitor_id=change.monitor_id or MANUAL_DEDUP_SEGMENT,
        org_id=change.org_id,
        occurred_at=occurred_at,
        custom_details={"incident_id": effect.incident_id},
    )
