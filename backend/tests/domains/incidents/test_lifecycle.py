"""Behavior of the human update lifecycle, through `declare()` and `post_update()`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.domains.incidents.lifecycle import IncidentResolvedError, declare, manual_dedup_key, post_update
from app.domains.incidents.models import OpenIncident, ResolveIncident
from app.domains.incidents.records import Incident, IncidentCreate, IncidentUpdateCreate

ORG = "org1"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def _declared(**overrides: object) -> Incident:
    """Declare a manual incident at T0 and return it.

    Args:
        overrides: Fields of the create body to replace.

    Returns:
        The declared incident.
    """
    body = IncidentCreate.model_validate({"title": "API errors", "body": "Looking into it.", **overrides})
    return declare(ORG, body, incident_id="inc1", update_id="upd1", now=T0).incident


def _post(incident: Incident, status: str, minutes: int, body: str = "An update.") -> tuple[Incident, object]:
    """Post one update and return the incident's next state and the effect.

    Args:
        incident: The incident.
        status: The update's status.
        minutes: Minutes after T0 to post at.
        body: The update's Markdown.

    Returns:
        The next state and the effect.
    """
    update = IncidentUpdateCreate.model_validate({"status": status, "body": body, "version": incident.version})
    posted = post_update(incident, update, update_id=f"upd-{minutes}", now=T0 + timedelta(minutes=minutes))
    return posted.incident, posted.effect


def test_declare_opens_a_manual_incident_through_the_same_sinks() -> None:
    """A manual incident carries the state machine's dedup format and an `OpenIncident`."""
    body = IncidentCreate(title="Checkout down", body="Investigating.", severity="critical", components=["m1", "m1"])

    declared = declare(ORG, body, incident_id="inc1", update_id="upd1", now=T0)

    assert declared.incident.source == "manual"
    assert declared.incident.monitor_id is None
    assert declared.incident.status == "investigating"
    assert declared.incident.components == ("m1",)
    assert declared.incident.dedup_key == manual_dedup_key(ORG, "inc1") == "org1:manual:inc1"
    assert declared.effect == OpenIncident(
        incident_id="inc1",
        dedup_key="org1:manual:inc1",
        severity="critical",
        summary="Checkout down",
        started_at=T0,
    )
    assert declared.update.status == "investigating"
    assert declared.update.posted_at == T0


def test_a_new_incident_cannot_start_resolved() -> None:
    """Declaring straight into `resolved` is refused."""
    with pytest.raises(ValidationError):
        IncidentCreate.model_validate({"title": "x", "body": "y", "status": "resolved"})


def test_update_lifecycle_walks_to_resolved_and_then_closes() -> None:
    """Investigating to identified to monitoring stays open; resolved closes it with one effect."""
    incident = _declared()

    incident, effect = _post(incident, "identified", 5)
    assert (incident.status, incident.version, effect) == ("identified", 2, None)
    incident, effect = _post(incident, "monitoring", 10)
    assert (incident.status, incident.version, effect, incident.resolved_at) == ("monitoring", 3, None, None)
    incident, effect = _post(incident, "resolved", 15)

    assert incident.status == "resolved"
    assert incident.is_resolved
    assert incident.resolved_at == T0 + timedelta(minutes=15)
    assert effect == ResolveIncident(
        incident_id="inc1",
        dedup_key="org1:manual:inc1",
        severity="error",
        summary="API errors has been resolved",
        started_at=T0,
        resolved_at=T0 + timedelta(minutes=15),
    )
    with pytest.raises(IncidentResolvedError):
        _post(incident, "monitoring", 20)


def test_status_may_step_back_while_open() -> None:
    """A tenant can move from monitoring back to investigating if the fix did not hold."""
    incident, _ = _post(_declared(), "monitoring", 5)

    incident, effect = _post(incident, "investigating", 10)

    assert incident.status == "investigating"
    assert effect is None


def test_update_bodies_are_sanitized() -> None:
    """Stored update bodies carry no raw HTML or script links."""
    declared = declare(
        ORG,
        IncidentCreate(title="t", body="<script>alert(1)</script>"),
        incident_id="inc1",
        update_id="upd1",
        now=T0,
    )
    update = IncidentUpdateCreate(status="identified", body="[x](javascript:alert(1))", version=1)
    posted = post_update(declared.incident, update, update_id="upd2", now=T0)

    assert declared.update.body == "&lt;script&gt;alert(1)&lt;/script&gt;"
    assert posted.update.body.startswith("[x](#")


def test_title_is_trimmed_and_required() -> None:
    """A blank title or body is refused."""
    with pytest.raises(ValidationError):
        IncidentCreate.model_validate({"title": "  ", "body": "y"})
    with pytest.raises(ValidationError):
        IncidentUpdateCreate.model_validate({"status": "identified", "body": " ", "version": 1})
