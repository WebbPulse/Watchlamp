"""Check events through their publisher."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.domains.checks.events import CheckEvents, StateChange
from app.domains.checks.models import CheckResult, Timings
from app.domains.checks.results import StoredCheckResult
from app.domains.incidents.models import MonitorState, OpenIncidentRecord
from app.events import InMemoryEventPublisher, PublishedEvent

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest

ORG = "org-a"
MONITOR = "mon-1"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
UP = MonitorState(org_id=ORG, monitor_id=MONITOR)


class RefusingPublisher:
    """A bus publisher whose every put fails."""

    def publish(self, detail_type: str, detail: Mapping[str, object]) -> None:
        """Refuse the event.

        Args:
            detail_type: The event's `detail-type`.
            detail: The event's `detail`.

        Raises:
            RuntimeError: Always.
        """
        del detail_type, detail
        msg = "throttled"
        raise RuntimeError(msg)


def stored() -> StoredCheckResult:
    """Build a stored primary result.

    Returns:
        The stored result.
    """
    return StoredCheckResult(
        monitor_id=MONITOR,
        result=CheckResult(
            outcome="up",
            status_code=200,
            latency_ms=12.0,
            timings=Timings(),
            error_kind=None,
            error_detail=None,
            final_url="https://example.com/",
            region="us-west-2",
            checked_at=T0,
        ),
        is_confirmation=False,
        in_maintenance=False,
    )


def test_a_completed_check_names_the_monitor_and_its_outcome() -> None:
    """The detail carries what the check found, without its error text or URL."""
    bus = InMemoryEventPublisher()

    CheckEvents(bus).completed(ORG, stored())

    assert bus.published == [
        PublishedEvent(
            detail_type="check.completed",
            detail={
                "org_id": ORG,
                "monitor_id": MONITOR,
                "outcome": "up",
                "status_code": 200,
                "latency_ms": 12.0,
                "error_kind": None,
                "region": "us-west-2",
                "is_confirmation": False,
                "in_maintenance": False,
                "checked_at": T0.isoformat(),
            },
        )
    ]


def test_a_state_change_names_both_sides_and_the_open_incident() -> None:
    """The detail carries the health before and after and the incident now open."""
    incident = OpenIncidentRecord(incident_id="inc-1", dedup_key="k", severity="critical", started_at=T0)
    down = UP.model_copy(update={"health": "down", "confirmed_down": 2, "open_incident": incident})
    change = StateChange.between(UP, down, T0)
    assert change is not None
    bus = InMemoryEventPublisher()

    CheckEvents(bus).state_changed(change)

    assert bus.published == [
        PublishedEvent(
            detail_type="check.state_changed",
            detail={
                "org_id": ORG,
                "monitor_id": MONITOR,
                "previous_health": "up",
                "health": "down",
                "previous_degraded": False,
                "degraded": False,
                "incident_id": "inc-1",
                "changed_at": T0.isoformat(),
            },
        )
    ]


def test_only_health_or_degraded_make_a_state_change() -> None:
    """A move in the failure count or the stamps alone is not a state change."""
    counted = UP.model_copy(update={"confirmed_down": 1, "last_observed_at": T0})

    assert StateChange.between(UP, counted, T0) is None
    assert StateChange.between(UP, UP.model_copy(update={"degraded": True}), T0) is not None


def test_a_refused_event_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    """The bus refusing either event never stops the shard.

    Args:
        caplog: The log capture fixture.
    """
    events = CheckEvents(RefusingPublisher())
    change = StateChange.between(UP, UP.model_copy(update={"health": "failing"}), T0)
    assert change is not None

    events.completed(ORG, stored())
    events.state_changed(change)

    assert [record.message for record in caplog.records] == [
        f"cannot publish check.completed for monitor {MONITOR}",
        f"cannot publish check.state_changed for monitor {MONITOR}",
    ]
