"""The human update lifecycle: declaring a manual incident and posting updates on any incident.

Pure functions over the stored records. Each returns the incident's next state, the update to
store beside it, and the sink effect the change implies, using the same `OpenIncident` and
`ResolveIncident` effects the state machine emits, so manual incidents flow through the same
sinks as detected ones.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from app.domains.incidents.models import OpenIncident, ResolveIncident
from app.domains.incidents.records import (
    MANUAL_DEDUP_SEGMENT,
    Incident,
    IncidentCreate,
    IncidentUpdate,
    IncidentUpdateCreate,
)
from app.domains.incidents.sanitize import sanitize_markdown

if TYPE_CHECKING:
    from datetime import datetime


class IncidentResolvedError(Exception):
    """The incident is resolved, so it takes no further updates."""


class Declared(NamedTuple):
    """A newly declared manual incident.

    Attributes:
        incident: The incident to store.
        update: Its first update.
        effect: The opening every sink receives.
    """

    incident: Incident
    update: IncidentUpdate
    effect: OpenIncident


class Posted(NamedTuple):
    """An update posted on an incident.

    Attributes:
        incident: The incident's next state.
        update: The update to store.
        effect: The resolution every sink receives, or None when the incident stays open.
    """

    incident: Incident
    update: IncidentUpdate
    effect: ResolveIncident | None


def manual_dedup_key(org_id: str, incident_id: str) -> str:
    """Return a manual incident's dedup key, in the state machine's format.

    Args:
        org_id: The owning org.
        incident_id: The incident.

    Returns:
        `<org>:manual:<incident_id>`.
    """
    return f"{org_id}:{MANUAL_DEDUP_SEGMENT}:{incident_id}"


def declare(org_id: str, body: IncidentCreate, *, incident_id: str, update_id: str, now: datetime) -> Declared:
    """Declare a manual incident with its first update.

    Args:
        org_id: The owning org.
        body: What the tenant wrote.
        incident_id: The new incident's id.
        update_id: The first update's id.
        now: The current time, timezone-aware.

    Returns:
        The incident, its first update and the `OpenIncident` effect.
    """
    incident = Incident(
        incident_id=incident_id,
        org_id=org_id,
        source="manual",
        monitor_id=None,
        dedup_key=manual_dedup_key(org_id, incident_id),
        title=body.title,
        severity=body.severity,
        status=body.status,
        components=tuple(body.components),
        started_at=now,
        resolved_at=None,
        version=1,
        created_at=now,
        updated_at=now,
    )
    update = IncidentUpdate(
        update_id=update_id,
        incident_id=incident_id,
        org_id=org_id,
        status=body.status,
        body=sanitize_markdown(body.body),
        posted_at=now,
    )
    effect = OpenIncident(
        incident_id=incident_id,
        dedup_key=incident.dedup_key,
        severity=incident.severity,
        summary=incident.title,
        started_at=now,
    )
    return Declared(incident=incident, update=update, effect=effect)


def post_update(incident: Incident, body: IncidentUpdateCreate, *, update_id: str, now: datetime) -> Posted:
    """Post a human update on an open incident.

    A `resolved` update closes the incident and yields the `ResolveIncident` every sink
    receives; any other status leaves it open and changes only what the page shows.

    Args:
        incident: The incident as currently stored.
        body: What the tenant wrote.
        update_id: The new update's id.
        now: The current time, timezone-aware.

    Returns:
        The incident's next state, the update and the resolution effect when there is one.

    Raises:
        IncidentResolvedError: When the incident is already resolved.
    """
    if incident.is_resolved:
        msg = f"incident {incident.incident_id} is resolved"
        raise IncidentResolvedError(msg)
    resolving = body.status == "resolved"
    resolved_at = now if resolving else None
    updated = incident.model_copy(
        update={
            "status": body.status,
            "resolved_at": resolved_at,
            "version": incident.version + 1,
            "updated_at": now,
        },
    )
    update = IncidentUpdate(
        update_id=update_id,
        incident_id=incident.incident_id,
        org_id=incident.org_id,
        status=body.status,
        body=sanitize_markdown(body.body),
        posted_at=now,
    )
    effect = (
        ResolveIncident(
            incident_id=incident.incident_id,
            dedup_key=incident.dedup_key,
            severity=incident.severity,
            summary=f"{incident.title} has been resolved",
            started_at=incident.started_at,
            resolved_at=now,
        )
        if resolving
        else None
    )
    return Posted(incident=updated, update=update, effect=effect)
