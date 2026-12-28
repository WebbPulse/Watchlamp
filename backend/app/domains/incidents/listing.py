"""The incident list, newest first, filtered by open or resolved and by monitor.

A page is read from the list entries stored in the order the incidents started, or, for one
monitor's incidents, from their own keys, which lead with the monitor and then the start. So a
page costs what it returns, however long the org's history is.

A cursor holds the position of the last incident returned, not an offset, so an incident that
opens or resolves between two pages never shifts the others.
"""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import chain
from typing import TYPE_CHECKING, Final, Literal, NamedTuple

from webbpulse.dynamodb import InvalidStartKey

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from app.domains.incidents.records import Incident, IncidentUpdate

IncidentState = Literal["open", "resolved"]
MAX_ID_BYTES: Final = 512
"""The longest incident or update id a cursor may name, well inside what a sort key can hold."""


def _aware_time_and_id(key: Mapping[str, object], *, time_field: str, id_field: str) -> tuple[datetime, str]:
    """Read the time and id a position is made of from a decoded cursor.

    Args:
        key: The decoded cursor.
        time_field: The field holding the time.
        id_field: The field holding the id.

    Returns:
        The time, in the zone it was written in, and the id.

    Raises:
        InvalidStartKey: When either is missing, or is not an aware time and an id a key can hold.
    """
    written, item_id = key.get(time_field), key.get(id_field)
    if not isinstance(written, str) or not isinstance(item_id, str):
        raise InvalidStartKey
    try:
        time = datetime.fromisoformat(written)
        id_bytes = len(item_id.encode())
    except ValueError as error:
        raise InvalidStartKey from error
    if time.tzinfo is None or id_bytes > MAX_ID_BYTES:
        raise InvalidStartKey
    return time, item_id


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
        started_at, incident_id = _aware_time_and_id(key, time_field="started_at", id_field="incident_id")
        try:
            return cls(started_at=started_at.astimezone(UTC), incident_id=incident_id)
        except OverflowError as error:
            raise InvalidStartKey from error

    def to_key(self) -> dict[str, str]:
        """Return the position as the key a cursor encodes.

        Returns:
            Each field by name.
        """
        return {"started_at": self.started_at.isoformat(), "incident_id": self.incident_id}


class UpdatePosition(NamedTuple):
    """Where an update stands in its incident's timeline, which is also what a page cursor carries.

    Attributes:
        posted_at: When it was posted, in the zone it is stored in, since its key is written in it.
        update_id: The update, which breaks ties between equal times.
    """

    posted_at: datetime
    update_id: str

    @classmethod
    def of(cls, update: IncidentUpdate) -> UpdatePosition:
        """Return an update's position.

        Args:
            update: The update.

        Returns:
            The position.
        """
        return cls(posted_at=update.posted_at, update_id=update.update_id)

    @classmethod
    def from_key(cls, key: Mapping[str, object]) -> UpdatePosition:
        """Read a position back from a decoded cursor.

        Args:
            key: The decoded cursor.

        Returns:
            The position.

        Raises:
            InvalidStartKey: When the cursor does not hold a position.
        """
        posted_at, update_id = _aware_time_and_id(key, time_field="posted_at", id_field="update_id")
        return cls(posted_at=posted_at, update_id=update_id)

    def to_key(self) -> dict[str, str]:
        """Return the position as the key a cursor encodes.

        Returns:
            Each field by name.
        """
        return {"posted_at": self.posted_at.isoformat(), "update_id": self.update_id}


class IncidentSlice(NamedTuple):
    """One page of a filtered list.

    Attributes:
        incidents: The page's incidents, newest first.
        last: The position to resume after, or None when there are no more.
    """

    incidents: list[Incident]
    last: IncidentPosition | None


def newest_first(sources: Iterable[list[Incident]], *, limit: int) -> IncidentSlice:
    """Merge what was read of each list into one page.

    An incident resolved between two reads can appear in both the open and the resolved list,
    so only its latest version is kept.

    Args:
        sources: The next incidents of each list, at least one more than `limit` from any list
            that holds that many.
        limit: The most incidents to return.

    Returns:
        The page and where to resume.
    """
    latest: dict[str, Incident] = {}
    for incident in chain.from_iterable(sources):
        known = latest.get(incident.incident_id)
        if known is None or known.version < incident.version:
            latest[incident.incident_id] = incident
    ordered = sorted(latest.values(), key=IncidentPosition.of, reverse=True)
    page = ordered[:limit]
    return IncidentSlice(incidents=page, last=IncidentPosition.of(page[-1]) if len(ordered) > limit else None)
