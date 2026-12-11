"""Incident events on the product bus: one per stored opening, update and resolution.

The engine and the incidents router publish `incident.opened`, `incident.updated` or
`incident.resolved` once the change is stored, so the status renderer re-renders the org's
pages that show the incident's monitors. The detail names the org, the monitor a detected
incident belongs to and every monitor the incident affects. A failed put is logged and
dropped: the incident is already stored, the nightly render catches the page up, and a shard
never stops over a status page.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal, TypedDict

from app.events import event_publisher

if TYPE_CHECKING:
    from app.domains.incidents.records import Incident
    from app.events import EventPublisher
    from app.settings import Settings

logger = logging.getLogger(__name__)

IncidentEventType = Literal["incident.opened", "incident.updated", "incident.resolved"]


class IncidentEventDetail(TypedDict):
    """The `detail` of an incident event.

    Attributes:
        org_id: The owning org.
        monitor_id: The monitor a detected incident belongs to, None for a manual one.
        monitor_ids: Every monitor the incident affects.
        incident_id: The incident.
        status: The incident's status after the change.
    """

    org_id: str
    monitor_id: str | None
    monitor_ids: list[str]
    incident_id: str
    status: str


def incident_detail(incident: Incident) -> IncidentEventDetail:
    """Build the event detail for an incident as stored.

    Args:
        incident: The incident after the change.

    Returns:
        The detail.
    """
    return {
        "org_id": incident.org_id,
        "monitor_id": incident.monitor_id,
        "monitor_ids": list(incident.components),
        "incident_id": incident.incident_id,
        "status": incident.status,
    }


class IncidentEvents:
    """Publishes incident changes to the bus without ever raising."""

    def __init__(self, publisher: EventPublisher) -> None:
        """Bind to a bus publisher.

        Args:
            publisher: Where events go.
        """
        self._publisher = publisher

    def publish(self, event_type: IncidentEventType, incident: Incident) -> None:
        """Publish one incident change, logging rather than raising a failure.

        Args:
            event_type: The change.
            incident: The incident after the change, already stored.
        """
        try:
            self._publisher.publish(event_type, incident_detail(incident))
        except Exception:
            logger.exception("cannot publish %s for incident %s", event_type, incident.incident_id)


def incident_events(settings: Settings) -> IncidentEvents:
    """Return the incident event publisher for the given settings.

    Args:
        settings: The settings naming the bus.

    Returns:
        The publisher over the product bus, or one that drops events where none is named.
    """
    return IncidentEvents(event_publisher(settings))
