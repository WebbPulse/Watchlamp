"""The incident dispatchers and the bridge to the alert sinks' event."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.domains.incidents.dispatch import (
    ALERT_SOURCE,
    IncidentDispatch,
    InMemoryDispatcher,
    NoopDispatcher,
    to_alert_event,
)
from app.domains.incidents.models import OpenIncident, ResolveIncident

T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
OPENING = OpenIncident(
    incident_id="inc-1",
    dedup_key="org-a:mon-1:inc-1",
    severity="critical",
    summary="Monitor mon-1 is down from us-west-2",
    started_at=T0,
)
RESOLUTION = ResolveIncident(
    incident_id="inc-1",
    dedup_key="org-a:mon-1:inc-1",
    severity="critical",
    summary="Monitor mon-1 has recovered",
    started_at=T0,
    resolved_at=T0 + timedelta(minutes=5),
)


def test_an_opening_becomes_a_trigger() -> None:
    """An opening is a `trigger` at the outage start, keyed by the incident's dedup key."""
    event = to_alert_event(IncidentDispatch(org_id="org-a", monitor_id="mon-1", effect=OPENING))

    assert event.action == "trigger"
    assert event.dedup_key == OPENING.dedup_key
    assert event.occurred_at == T0
    assert event.monitor_id == "mon-1"
    assert event.org_id == "org-a"
    assert event.source == ALERT_SOURCE
    assert event.custom_details == {"incident_id": "inc-1"}


def test_a_resolution_becomes_a_resolve_with_the_same_key() -> None:
    """A resolution is a `resolve` at the recovery time, paired with its trigger by key."""
    event = to_alert_event(IncidentDispatch(org_id="org-a", monitor_id="mon-1", effect=RESOLUTION))

    assert event.action == "resolve"
    assert event.dedup_key == OPENING.dedup_key
    assert event.occurred_at == RESOLUTION.resolved_at


def test_a_manual_incident_names_the_manual_segment_as_its_monitor() -> None:
    """A manual incident has no monitor, so the event carries `manual` like its dedup key."""
    event = to_alert_event(IncidentDispatch(org_id="org-a", monitor_id=None, effect=OPENING))

    assert event.monitor_id == "manual"


def test_the_in_memory_dispatcher_records_in_order_and_the_noop_drops() -> None:
    """The fake keeps every change in order; the default accepts and discards them."""
    recorder = InMemoryDispatcher()
    first = IncidentDispatch(org_id="org-a", monitor_id="mon-1", effect=OPENING)
    second = IncidentDispatch(org_id="org-a", monitor_id="mon-1", effect=RESOLUTION)

    recorder.dispatch(first)
    recorder.dispatch(second)
    NoopDispatcher().dispatch(first)

    assert recorder.sent == [first, second]
