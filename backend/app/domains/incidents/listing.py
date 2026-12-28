"""The incident list, newest first, filtered by open or resolved and by monitor.

A monitor incident's id leads with its monitor and a manual one's with the time it was
declared, so the stored key order of an org's incidents is not the order they started in. A
page therefore reads every incident the filters match, sorts them by `started_at` and cuts the
page out, and the total is the exact size of what was read. The monitor filter narrows the read
itself to that monitor's incidents.

A cursor holds the position of the last incident returned, not an offset, so an incident that
opens or resolves between two pages never shifts the others.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Literal, NamedTuple

from webbpulse.dynamodb import InvalidStartKey
from webbpulse.listing import ListTotal

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.domains.incidents.records import Incident

IncidentState = Literal["open", "resolved"]


class IncidentFilter(NamedTuple):
    """Which of an org's incidents a list holds.

    Attributes:
        state: `open` or `resolved` incidents only, or None for both.
        monitor_id: The monitor the incidents belong to, or None for every incident. A manual
            incident belongs to no monitor, whatever components it names.
    """

    state: IncidentState | None = None
    monitor_id: str | None = None

    def scope(self, org_id: str) -> str:
        """Return the scope a cursor of this list is bound to.

        Args:
            org_id: The org whose list it is.

        Returns:
            The org and each filter.
        """
        return f"{org_id}#{self.state or ''}#{self.monitor_id or ''}"


class IncidentPosition(NamedTuple):
    """Where an incident stands in the list, which is also what a page cursor carries.

    Attributes:
        started_at: When it started.
        incident_id: The incident, which breaks ties between equal starts.
    """

    started_at: datetime
    incident_id: str

    @classmethod
    def of(cls, incident: Incident) -> IncidentPosition:
        """Return an incident's position.

        Args:
            incident: The incident.

        Returns:
            The position.
        """
        return cls(started_at=incident.started_at, incident_id=incident.incident_id)

    @classmethod
    def from_key(cls, key: Mapping[str, object]) -> IncidentPosition:
        """Read a position back from a decoded cursor.

        Args:
            key: The decoded cursor.

        Returns:
            The position.

        Raises:
            InvalidStartKey: When the cursor does not hold a position.
        """
        started_at, incident_id = key.get("started_at"), key.get("incident_id")
        if not isinstance(started_at, str) or not isinstance(incident_id, str):
            raise InvalidStartKey
        try:
            parsed = datetime.fromisoformat(started_at)
        except ValueError as error:
            raise InvalidStartKey from error
        if parsed.tzinfo is None:
            raise InvalidStartKey
        return cls(started_at=parsed, incident_id=incident_id)

    def to_key(self) -> dict[str, str]:
        """Return the position as the key a cursor encodes.

        Returns:
            Each field by name.
        """
        return {"started_at": self.started_at.isoformat(), "incident_id": self.incident_id}


class IncidentSlice(NamedTuple):
    """One page cut out of a filtered list.

    Attributes:
        incidents: The page's incidents, newest first.
        last: The position to resume after, or None when there are no more.
        total: How many incidents the filters match.
    """

    incidents: list[Incident]
    last: IncidentPosition | None
    total: ListTotal


def newest_first(incidents: list[Incident], *, limit: int, after: IncidentPosition | None) -> IncidentSlice:
    """Cut one page out of every incident a list holds.

    Args:
        incidents: Every incident the filters match, in any order.
        limit: The most incidents to return.
        after: The position the previous page ended at, or None for the first page.

    Returns:
        The page, where to resume and the list's exact total.
    """
    ordered = sorted(incidents, key=IncidentPosition.of, reverse=True)
    if after is not None:
        ordered = [incident for incident in ordered if IncidentPosition.of(incident) < after]
    page = ordered[:limit]
    return IncidentSlice(
        incidents=page,
        last=IncidentPosition.of(page[-1]) if len(ordered) > limit else None,
        total=ListTotal.exact(len(incidents)),
    )
