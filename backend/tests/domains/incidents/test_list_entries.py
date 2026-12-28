"""The list entry stored beside every incident, on the mocked table."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest
from boto3.dynamodb.conditions import Key

from app.domains.incidents.lifecycle import declare, post_update
from app.domains.incidents.records import Incident, IncidentCreate, IncidentUpdateCreate
from app.domains.incidents.repository import (
    IncidentConflictError,
    IncidentRepository,
    ended_entry_key,
    ended_pk,
    incident_repository,
    list_entry_key,
    list_pk,
)
from app.settings import get_settings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.incidents.listing import IncidentState
    from app.domains.incidents.records import UpdateStatus

ORG = "org-1"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


@pytest.fixture
def repository(table: Table) -> IncidentRepository:
    """Return the incident repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    return incident_repository(get_settings())


def _declared(repository: IncidentRepository, incident_id: str, now: datetime) -> Incident:
    """Declare and store a manual incident.

    Args:
        repository: The incident repository.
        incident_id: The incident's id.
        now: When it is declared.

    Returns:
        The stored incident.
    """
    body = IncidentCreate(title="API errors", body="Investigating.")
    declared = declare(ORG, body, incident_id=incident_id, update_id=f"{incident_id}-1", now=now)
    repository.create(declared.incident, declared.update)
    return declared.incident


def _posted(repository: IncidentRepository, incident: Incident, status: UpdateStatus, now: datetime) -> Incident:
    """Post and store an update.

    Args:
        repository: The incident repository.
        incident: The incident as it was read.
        status: The update's status.
        now: When it is posted.

    Returns:
        The incident after the update.
    """
    body = IncidentUpdateCreate(status=status, body="Update.", version=incident.version)
    posted = post_update(incident, body, update_id=f"{incident.incident_id}-{incident.version + 1}", now=now)
    repository.post(posted.incident, posted.update, expected_version=incident.version)
    return posted.incident


def _entries(repository: IncidentRepository, state: IncidentState) -> list[tuple[str, int]]:
    """Read one list's entries in stored order.

    Args:
        repository: The incident repository.
        state: Which list.

    Returns:
        Each entry's incident id and version.
    """
    page = repository.query(Key("PK").eq(list_pk(ORG, state)))
    return [(str(item["incident_id"]), int(item["version"])) for item in page.items]


def test_entries_are_stored_in_the_order_incidents_started(repository: IncidentRepository) -> None:
    """A later start sorts after an earlier one, whatever the ids or fractions of a second."""
    _declared(repository, "a", T0 + timedelta(milliseconds=500))
    _declared(repository, "z", T0)
    _declared(repository, "b", T0 + timedelta(seconds=1))

    assert _entries(repository, "open") == [("z", 1), ("a", 1), ("b", 1)]
    assert _entries(repository, "resolved") == []


def test_an_update_refreshes_the_entry_and_resolving_moves_it(repository: IncidentRepository) -> None:
    """The entry always holds the incident's latest version, in the list its state belongs to."""
    incident = _declared(repository, "a", T0)

    identified = _posted(repository, incident, "identified", T0 + timedelta(minutes=1))
    assert _entries(repository, "open") == [("a", 2)]

    _posted(repository, identified, "resolved", T0 + timedelta(minutes=2))
    assert _entries(repository, "open") == []
    assert _entries(repository, "resolved") == [("a", 3)]


def test_resolved_incidents_are_stored_in_the_order_they_were_resolved(repository: IncidentRepository) -> None:
    """An incident enters the ended list only once resolved, sorted by that time and not its start."""
    long_running = _declared(repository, "long", T0)
    short = _declared(repository, "short", T0 + timedelta(days=1))
    _declared(repository, "open", T0)

    _posted(repository, short, "resolved", T0 + timedelta(days=2))
    _posted(repository, long_running, "resolved", T0 + timedelta(days=20))

    page = repository.query(Key("PK").eq(ended_pk(ORG)))
    assert [(item["incident_id"], int(item["version"])) for item in page.items] == [("short", 2), ("long", 2)]


def test_a_refused_update_leaves_the_entry_alone(repository: IncidentRepository) -> None:
    """An update that loses its race changes neither the incident nor its entry."""
    incident = _declared(repository, "a", T0)
    _posted(repository, incident, "identified", T0 + timedelta(minutes=1))

    with pytest.raises(IncidentConflictError):
        _posted(repository, incident, "resolved", T0 + timedelta(minutes=2))

    assert _entries(repository, "open") == [("a", 2)]
    assert _entries(repository, "resolved") == []


def test_the_entry_key_is_the_same_in_every_time_zone() -> None:
    """An equal instant written in another zone names the same entry."""
    elsewhere = T0.astimezone(timezone(timedelta(hours=-8)))

    assert list_entry_key(ORG, "open", elsewhere, "a") == list_entry_key(ORG, "open", T0, "a")
    assert ended_entry_key(ORG, elsewhere, "a") == ended_entry_key(ORG, T0, "a")
