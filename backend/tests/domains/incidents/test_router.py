"""The `/v1/incidents` API, exercised through HTTP against the mocked table."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from webbpulse.dynamodb import InvalidStartKey, encode_start_key

from app.domains.incidents.dispatch import InMemoryDispatcher
from app.domains.incidents.events import IncidentEvents
from app.domains.incidents.listing import IncidentFilter, IncidentPosition
from app.domains.incidents.models import (
    MonitorState,
    OpenIncident,
    OpenIncidentRecord,
    ResolveIncident,
    deterministic_incident_id,
)
from app.domains.incidents.records import Incident
from app.domains.incidents.repository import (
    IncidentRepository,
    incident_key,
    incident_repository,
    list_entry_key,
    updates_pk,
)
from app.domains.incidents.router import get_clock, get_dispatcher, get_events
from app.events import InMemoryEventPublisher, PublishedEvent
from app.settings import get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from httpx2 import Response
    from mypy_boto3_dynamodb.service_resource import Table

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class Clock:
    """A settable clock the router reads through its `get_clock` dependency.

    Attributes:
        now: The time it reports.
    """

    def __init__(self) -> None:
        """Start the clock at T0."""
        self.now = T0

    def advance(self, minutes: int) -> None:
        """Move the clock forward.

        Args:
            minutes: How far.
        """
        self.now += timedelta(minutes=minutes)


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


@pytest.fixture
def clock(client: TestClient, repository: IncidentRepository) -> Iterator[Clock]:
    """Pin the router's clock.

    Args:
        client: The test client whose app is overridden.
        repository: The repository, requested so the table exists.

    Yields:
        The clock.
    """
    _ = repository
    pinned = Clock()
    app: Any = client.app
    app.dependency_overrides[get_clock] = lambda: pinned.now
    yield pinned
    app.dependency_overrides.pop(get_clock, None)


@pytest.fixture
def dispatcher(client: TestClient) -> Iterator[InMemoryDispatcher]:
    """Record what the router dispatches.

    Args:
        client: The test client whose app is overridden.

    Yields:
        The recording dispatcher.
    """
    recorder = InMemoryDispatcher()
    app: Any = client.app
    app.dependency_overrides[get_dispatcher] = lambda: recorder
    yield recorder
    app.dependency_overrides.pop(get_dispatcher, None)


@pytest.fixture
def bus(client: TestClient) -> Iterator[InMemoryEventPublisher]:
    """Record what the router publishes to the product bus.

    Args:
        client: The test client whose app is overridden.

    Yields:
        The recording publisher.
    """
    recorder = InMemoryEventPublisher()
    app: Any = client.app
    app.dependency_overrides[get_events] = lambda: IncidentEvents(recorder)
    yield recorder
    app.dependency_overrides.pop(get_events, None)


def _monitor_incident(
    repository: IncidentRepository, now: datetime, monitor_id: str = "mon1", *, resolved_at: datetime | None = None
) -> Incident:
    """Store a monitor-detected incident and the monitor state holding it open, as the engine does.

    Args:
        repository: The incident repository.
        now: When it opened.
        monitor_id: The monitor.
        resolved_at: When it was resolved, or None to leave it open.

    Returns:
        The stored incident.
    """
    incident_id = deterministic_incident_id(ORG_A, monitor_id, now)
    incident = Incident(
        incident_id=incident_id,
        org_id=ORG_A,
        source="monitor",
        monitor_id=monitor_id,
        dedup_key=f"{ORG_A}:{monitor_id}:{incident_id}",
        title="Homepage is down",
        severity="critical",
        status="investigating" if resolved_at is None else "resolved",
        components=(monitor_id,),
        started_at=now,
        resolved_at=resolved_at,
        version=1,
        created_at=now,
        updated_at=now,
    )
    record = OpenIncidentRecord(
        incident_id=incident_id, dedup_key=incident.dedup_key, severity="critical", started_at=now
    )
    state = MonitorState(
        org_id=ORG_A,
        monitor_id=monitor_id,
        health="down",
        confirmed_down=3,
        failing_since=now,
        open_incident=record,
    )
    repository.put({**incident.model_dump(mode="json", exclude_none=True), **incident_key(ORG_A, incident_id)})
    if resolved_at is not None:
        return incident
    repository.commit([repository.state_action(state, expected_version=0)])
    return incident


def _declare(client: TestClient, headers: dict[str, str] = A, **overrides: object) -> dict[str, Any]:
    """Declare a manual incident and assert it succeeded.

    Args:
        client: The test client.
        headers: The caller's credential.
        overrides: Body fields to replace.

    Returns:
        The response body: the first update with its incident.
    """
    body: dict[str, Any] = {"title": "API errors", "body": "Investigating elevated errors.", "components": ["m1"]}
    body.update(overrides)
    response = client.post("/v1/incidents", json=body, headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


class Posted(NamedTuple):
    """The outcome of posting an update.

    Attributes:
        status_code: The HTTP status.
        body: The decoded JSON body.
    """

    status_code: int
    body: dict[str, Any]


def _post(client: TestClient, incident_id: str, status: str, version: int, body: str = "Update.") -> Posted:
    """Post an update and return its status and body.

    Args:
        client: The test client.
        incident_id: The incident.
        status: The update's status.
        version: The incident version it was written against.
        body: The update's Markdown.

    Returns:
        The status and body.
    """
    response = client.post(
        f"/v1/incidents/{incident_id}/updates",
        json={"status": status, "body": body, "version": version},
        headers=A,
    )
    decoded: dict[str, Any] = response.json()
    return Posted(status_code=response.status_code, body=decoded)


@pytest.mark.usefixtures("clock")
def test_declare_then_read_round_trips(client: TestClient) -> None:
    """A declared incident reads back as manual, investigating, version 1, in the caller's org."""
    created = _declare(client)
    incident = created["incident"]

    assert created["status"] == "investigating"
    assert incident["org_id"] == ORG_A
    assert incident["source"] == "manual"
    assert incident["dedup_key"] == f"{ORG_A}:manual:{incident['incident_id']}"
    assert incident["version"] == 1
    assert client.get(f"/v1/incidents/{incident['incident_id']}", headers=A).json() == incident


def test_update_lifecycle_through_the_api(client: TestClient, clock: Clock) -> None:
    """Updates move the incident through its statuses, list newest first, and resolve it."""
    incident_id = _declare(client)["incident"]["incident_id"]
    for version, status in enumerate(("identified", "monitoring", "resolved"), start=1):
        clock.advance(5)
        response = _post(client, incident_id, status, version)
        assert response.status_code == 201, response.body
        assert response.body["incident"]["status"] == status

    incident = client.get(f"/v1/incidents/{incident_id}", headers=A).json()
    updates = client.get(f"/v1/incidents/{incident_id}/updates", headers=A).json()

    assert incident["status"] == "resolved"
    assert incident["version"] == 4
    assert incident["resolved_at"] == (T0 + timedelta(minutes=15)).isoformat().replace("+00:00", "Z")
    assert [update["status"] for update in updates["items"]] == [
        "resolved",
        "monitoring",
        "identified",
        "investigating",
    ]
    assert (updates["total"], updates["total_is_lower_bound"], updates["next_cursor"]) == (4, False, None)


@pytest.mark.usefixtures("clock")
def test_a_resolved_incident_takes_no_more_updates(client: TestClient) -> None:
    """Posting on a resolved incident is a 409."""
    incident_id = _declare(client)["incident"]["incident_id"]
    assert _post(client, incident_id, "resolved", 1).status_code == 201

    response = _post(client, incident_id, "monitoring", 2)

    assert response.status_code == 409
    assert response.body["error_code"] == "INCIDENT_RESOLVED"


@pytest.mark.usefixtures("clock")
def test_a_stale_version_is_a_conflict(client: TestClient) -> None:
    """An update written against an old version is refused and stores nothing."""
    incident_id = _declare(client)["incident"]["incident_id"]
    assert _post(client, incident_id, "identified", 1).status_code == 201

    response = _post(client, incident_id, "monitoring", 1)

    assert response.status_code == 409
    assert response.body["error_code"] == "VERSION_CONFLICT"
    assert len(client.get(f"/v1/incidents/{incident_id}/updates", headers=A).json()["items"]) == 2


@pytest.mark.usefixtures("clock")
def test_update_bodies_are_stored_sanitized(client: TestClient) -> None:
    """Script tags and script links never reach storage or a response."""
    created = _declare(client, body="<img src=x onerror=alert(1)>")
    incident_id = created["incident"]["incident_id"]
    posted = _post(client, incident_id, "identified", 1, body="[fix](javascript:alert(1))").body
    stored = client.get(f"/v1/incidents/{incident_id}/updates", headers=A).json()["items"]

    assert created["body"] == "&lt;img src=x onerror=alert(1)&gt;"
    assert posted["body"].startswith("[fix](#")
    assert all("<" not in update["body"] and "javascript:" not in update["body"] for update in stored)


@pytest.mark.usefixtures("clock")
def test_another_orgs_incident_is_not_found(client: TestClient) -> None:
    """An incident id from another org reads, lists and takes updates as not found."""
    incident_id = _declare(client)["incident"]["incident_id"]
    url = f"/v1/incidents/{incident_id}"

    assert client.get(url, headers=B).status_code == 404
    assert client.get(f"{url}/updates", headers=B).status_code == 404
    assert (
        client.post(f"{url}/updates", json={"status": "resolved", "body": "x", "version": 1}, headers=B).status_code
        == 404
    )
    assert client.get("/v1/incidents", headers=B).json()["items"] == []


@pytest.mark.usefixtures("clock")
def test_unbound_credentials_are_refused(client: TestClient) -> None:
    """A credential bound to no org gets a 403."""
    response = client.post("/v1/incidents", json={"title": "x", "body": "y"}, headers=auth_headers(None))

    assert response.status_code == 403


@pytest.mark.usefixtures("clock")
def test_incidents_page_with_an_org_scoped_cursor(client: TestClient) -> None:
    """Listing pages through every incident, and another org's cursor is refused."""
    for index in range(3):
        _declare(client, title=f"Incident {index}")

    first = client.get("/v1/incidents", params={"limit": 2}, headers=A).json()
    second = client.get("/v1/incidents", params={"limit": 2, "cursor": first["next_cursor"]}, headers=A).json()
    stolen = client.get("/v1/incidents", params={"cursor": first["next_cursor"]}, headers=B)

    assert len(first["items"]) + len(second["items"]) == 3
    assert (first["total"], first["total_is_lower_bound"]) == (3, False)
    assert second["next_cursor"] is None
    assert (second["total"], second["total_is_lower_bound"]) == (None, False)
    assert stolen.status_code == 400


def _ids(client: TestClient, **params: str | int) -> list[str]:
    """List the caller's incidents and return their ids.

    Args:
        client: The test client.
        params: The query parameters.

    Returns:
        The incident ids, in the order listed.
    """
    response = client.get("/v1/incidents", params=params, headers=A)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert (body["total"], body["total_is_lower_bound"]) == (len(body["items"]), False)
    return [str(item["incident_id"]) for item in body["items"]]


def test_filters_by_state_and_monitor_newest_first(
    client: TestClient, clock: Clock, repository: IncidentRepository
) -> None:
    """Monitor and manual incidents interleave by start, and each filter keeps only its own."""
    old = _monitor_incident(repository, T0, "mon2", resolved_at=T0 + timedelta(minutes=5)).incident_id
    clock.advance(10)
    manual = _declare(client, components=["mon1"])["incident"]["incident_id"]
    half_second = T0 + timedelta(minutes=20, milliseconds=500)
    recent = _monitor_incident(repository, half_second, "mon1", resolved_at=T0 + timedelta(minutes=25)).incident_id
    clock.advance(20)
    current = _monitor_incident(repository, clock.now, "mon1").incident_id
    _monitor_incident(repository, clock.now, "mon1-b")
    lookalike = f"mon1-b-{current.removeprefix('mon1-')}"

    assert _ids(client) == [lookalike, current, recent, manual, old]
    assert _ids(client, state="open") == [lookalike, current, manual]
    assert _ids(client, state="resolved") == [recent, old]
    assert _ids(client, monitor_id="mon1") == [current, recent]
    assert _ids(client, monitor_id="mon1", state="resolved") == [recent]
    assert _ids(client, monitor_id="mon3") == []


def test_resolving_moves_an_incident_between_the_lists(client: TestClient, clock: Clock) -> None:
    """A manual incident leaves the open list for the resolved one when it is resolved."""
    incident_id = _declare(client)["incident"]["incident_id"]
    assert _ids(client, state="open") == [incident_id]
    clock.advance(5)

    assert _post(client, incident_id, "resolved", 1).status_code == 201

    assert _ids(client, state="open") == []
    assert _ids(client, state="resolved") == [incident_id]


def test_a_filtered_list_pages_to_its_last_page(client: TestClient, clock: Clock) -> None:
    """Pages follow on newest first, a new incident shifts nothing, and only page one has the total."""
    declared: list[str] = []
    for _ in range(4):
        declared.append(_declare(client)["incident"]["incident_id"])
        clock.advance(1)
    first = client.get("/v1/incidents", params={"state": "open", "limit": 2}, headers=A).json()
    _declare(client, title="Declared between pages")

    second = client.get(
        "/v1/incidents", params={"state": "open", "limit": 2, "cursor": first["next_cursor"]}, headers=A
    ).json()

    listed = [item["incident_id"] for item in first["items"] + second["items"]]
    assert listed == declared[::-1]
    assert (first["total"], second["total"], second["next_cursor"]) == (4, None, None)


@pytest.mark.usefixtures("clock")
def test_a_cursor_is_bound_to_its_filters(client: TestClient) -> None:
    """A cursor from the open list is refused by the resolved one and by a monitor's."""
    for index in range(2):
        _declare(client, title=f"Incident {index}")
    cursor = client.get("/v1/incidents", params={"state": "open", "limit": 1}, headers=A).json()["next_cursor"]

    for other in ({"state": "resolved"}, {"state": "open", "monitor_id": "mon1"}, {}):
        response = client.get("/v1/incidents", params={**other, "cursor": cursor}, headers=A)
        assert response.status_code == 400
        assert response.json()["error_code"] == "INVALID_CURSOR"


@pytest.mark.parametrize(
    "wanted",
    [
        IncidentFilter(),
        IncidentFilter(state="open"),
        IncidentFilter(state="resolved"),
        IncidentFilter(monitor_id="mon1"),
        IncidentFilter(state="open", monitor_id="mon1"),
    ],
)
def test_a_forged_cursor_never_leaves_the_callers_org(
    client: TestClient, repository: IncidentRepository, wanted: IncidentFilter
) -> None:
    """A cursor carrying another org's keys still reads only the caller's own partitions."""
    _monitor_incident(repository, T0, "mon1", resolved_at=T0 + timedelta(minutes=5))
    _monitor_incident(repository, T0 + timedelta(minutes=10), "mon1")
    after = T0 + timedelta(days=1)
    key = {
        **list_entry_key(ORG_A, "open", after, "mon1-z"),
        "started_at": after.isoformat(),
        "incident_id": "mon1-z",
    }

    def listed(org_id: str) -> int:
        """List with the key above, in a cursor scoped to the caller's own list.

        Args:
            org_id: The caller's org.

        Returns:
            How many incidents came back.
        """
        cursor = encode_start_key(key, scope=wanted.scope(org_id))
        params = {**wanted._asdict(), "cursor": cursor}
        response = client.get(
            "/v1/incidents",
            params={name: value for name, value in params.items() if value is not None},
            headers=auth_headers(org_id),
        )
        assert response.status_code == 200, response.text
        return len(response.json()["items"])

    assert listed(ORG_A) > 0
    assert listed(ORG_B) == 0


@pytest.mark.parametrize(
    "key",
    [
        {"PK": "x"},
        {"started_at": "soon", "incident_id": "i"},
        {"started_at": "2026-12-09T12:00:00", "incident_id": "i"},
        {"started_at": "0001-01-01T00:00:00+01:00", "incident_id": "i"},
        {"started_at": "2026-12-09T12:00:00+00:00", "incident_id": "i" * 513},
        {"started_at": "2026-12-09T12:00:00+00:00", "incident_id": "\ud800"},
    ],
)
def test_a_cursor_without_a_position_is_refused(key: dict[str, str]) -> None:
    """A decoded cursor that holds no storable aware start and incident id is invalid."""
    with pytest.raises(InvalidStartKey):
        IncidentPosition.from_key(key)


def _updates(client: TestClient, incident_id: str, **params: str | int) -> Response:
    """Ask for a page of an incident's updates as org A.

    Args:
        client: The test client.
        incident_id: The incident.
        params: The query parameters.

    Returns:
        The response.
    """
    return client.get(f"/v1/incidents/{incident_id}/updates", params=params, headers=A)


def test_updates_page_to_the_end_of_the_timeline(client: TestClient, clock: Clock) -> None:
    """Pages of updates join into the whole timeline, and two posted at once are both kept."""
    incident_id = _declare(client)["incident_id"]
    for version in range(1, 5):
        clock.advance(version % 2)
        _post(client, incident_id, "monitoring", version, body=f"Update {version}.")

    bodies: list[str] = []
    params: dict[str, str | int] = {"limit": 2}
    while True:
        page = _updates(client, incident_id, **params).json()
        bodies.extend(item["body"] for item in page["items"])
        if page["next_cursor"] is None:
            break
        params["cursor"] = page["next_cursor"]

    everything = [item["body"] for item in _updates(client, incident_id).json()["items"]]
    assert len(everything) == 5
    assert bodies == everything


@pytest.mark.usefixtures("clock")
def test_a_forged_updates_cursor_never_leaves_the_incident(client: TestClient) -> None:
    """Keys of another org's timeline in a correctly scoped cursor are refused, or ignored beside a position."""
    mine = _declare(client)["incident_id"]
    theirs = _declare(client, B)["incident_id"]
    own = _updates(client, mine).json()["items"]
    foreign_key = {"PK": updates_pk(ORG_B, theirs), "SK": "UPD#9999"}
    position = {"posted_at": (T0 + timedelta(days=1)).isoformat(), "update_id": "z"}
    scope = f"{ORG_A}:{mine}"

    bare = _updates(client, mine, cursor=encode_start_key(foreign_key, scope=scope) or "")
    beside = _updates(client, mine, cursor=encode_start_key({**foreign_key, **position}, scope=scope) or "")

    assert (bare.status_code, bare.json()["error_code"]) == (400, "INVALID_CURSOR")
    assert beside.status_code == 200, beside.text
    assert beside.json()["items"] == own


@pytest.mark.parametrize(
    "key",
    [
        {"PK": f"ORG#{ORG_A}#INC#i", "SK": "UPD#2026-12-09T12:00:00.000000+00:00#u"},
        {"posted_at": "2026-12-09T12:00:00+00:00"},
        {"posted_at": "soon", "update_id": "u"},
        {"posted_at": "2026-12-09T12:00:00", "update_id": "u"},
        {"posted_at": "2026-12-09T12:00:00+00:00", "update_id": "u" * 513},
        {"posted_at": "2026-12-09T12:00:00+00:00", "update_id": "\ud800"},
    ],
)
@pytest.mark.usefixtures("clock")
def test_an_updates_cursor_without_a_position_is_refused(client: TestClient, key: dict[str, str]) -> None:
    """A cursor issued before positions, or holding no storable position, gets 400."""
    incident_id = _declare(client)["incident_id"]
    cursor = encode_start_key(key, scope=f"{ORG_A}:{incident_id}")
    assert cursor is not None

    response = _updates(client, incident_id, cursor=cursor)

    assert (response.status_code, response.json()["error_code"]) == (400, "INVALID_CURSOR")


@pytest.mark.usefixtures("clock")
def test_an_unknown_state_is_refused(client: TestClient) -> None:
    """Only `open` and `resolved` name a state."""
    assert client.get("/v1/incidents", params={"state": "closed"}, headers=A).status_code == 422


@pytest.mark.usefixtures("clock")
def test_include_total_false_skips_the_count(client: TestClient) -> None:
    """A caller that declines the total gets none, even on the first page."""
    _declare(client)

    body = client.get("/v1/incidents", params={"include_total": "false"}, headers=A).json()

    assert len(body["items"]) == 1
    assert (body["total"], body["total_is_lower_bound"]) == (None, False)


def test_a_monitor_incident_takes_human_updates(
    client: TestClient, clock: Clock, repository: IncidentRepository
) -> None:
    """An incident the state machine opened accepts the same updates as a manual one."""
    incident = Incident(
        incident_id="mon1-20261209T120000000000Z",
        org_id=ORG_A,
        source="monitor",
        monitor_id="mon1",
        dedup_key=f"{ORG_A}:mon1:mon1-20261209T120000000000Z",
        title="Homepage is down",
        severity="critical",
        status="investigating",
        components=("mon1",),
        started_at=clock.now,
        resolved_at=None,
        version=1,
        created_at=clock.now,
        updated_at=clock.now,
    )
    repository.put({**incident.model_dump(mode="json", exclude_none=True), **incident_key(ORG_A, incident.incident_id)})

    response = _post(client, incident.incident_id, "identified", 1, body="Bad deploy; rolling back.")

    assert response.status_code == 201, response.body
    assert response.body["incident"]["monitor_id"] == "mon1"


def test_resolving_a_monitor_incident_by_hand_releases_the_monitor(
    client: TestClient, clock: Clock, repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """A manual resolve clears the monitor's open incident and restarts it from up."""
    incident = _monitor_incident(repository, clock.now)
    clock.advance(10)

    response = _post(client, incident.incident_id, "resolved", 1, body="Rolled back.")

    assert response.status_code == 201, response.body
    stored = repository.monitor_state(ORG_A, "mon1")
    assert stored.state.open_incident is None
    assert stored.state.health == "up"
    assert stored.state.confirmed_down == 0
    assert stored.version == 2
    [change] = dispatcher.sent
    assert isinstance(change.effect, ResolveIncident)
    assert change.monitor_id == "mon1"
    assert change.effect.dedup_key == incident.dedup_key


def test_a_non_resolving_update_leaves_the_monitor_holding_its_incident(
    client: TestClient, clock: Clock, repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """Only a resolve touches the monitor state or dispatches anything."""
    incident = _monitor_incident(repository, clock.now)

    response = _post(client, incident.incident_id, "identified", 1)

    assert response.status_code == 201, response.body
    stored = repository.monitor_state(ORG_A, "mon1")
    assert stored.state.open_incident is not None
    assert stored.version == 1
    assert dispatcher.sent == []


def test_a_manual_resolve_leaves_a_monitor_holding_another_incident(
    client: TestClient, clock: Clock, repository: IncidentRepository
) -> None:
    """Resolving an older incident by hand does not release the monitor's current one."""
    stale = _monitor_incident(repository, clock.now)
    current = OpenIncidentRecord(
        incident_id="mon1-newer", dedup_key=f"{ORG_A}:mon1:mon1-newer", severity="critical", started_at=clock.now
    )
    held = repository.monitor_state(ORG_A, "mon1")
    newer = held.state.model_copy(update={"open_incident": current})
    repository.commit([repository.state_action(newer, expected_version=held.version)])

    response = _post(client, stale.incident_id, "resolved", 1)

    assert response.status_code == 201, response.body
    stored = repository.monitor_state(ORG_A, "mon1")
    assert stored.state.open_incident == current


@pytest.mark.usefixtures("clock")
def test_declaring_dispatches_an_opening_with_no_monitor(client: TestClient, dispatcher: InMemoryDispatcher) -> None:
    """A manual incident's opening reaches the dispatcher with its manual dedup key."""
    created = _declare(client)

    [change] = dispatcher.sent
    assert isinstance(change.effect, OpenIncident)
    assert change.monitor_id is None
    assert change.org_id == ORG_A
    assert change.effect.dedup_key == created["incident"]["dedup_key"]


def test_a_credential_bound_to_no_org_is_forbidden(client: TestClient, repository: IncidentRepository) -> None:
    """The shared org dependency refuses an unbound credential here as it does for monitors."""
    _ = repository
    response = client.get("/v1/incidents", headers=auth_headers(None))

    assert response.status_code == 403
    assert response.json()["error_code"] == "NO_ORGANIZATION"


@pytest.mark.usefixtures("clock")
def test_declaring_publishes_an_opening_naming_its_components(client: TestClient, bus: InMemoryEventPublisher) -> None:
    """A manual incident's opening reaches the bus with the monitors it affects."""
    created = _declare(client, components=["m1", "m2"])

    assert bus.published == [
        PublishedEvent(
            detail_type="incident.opened",
            detail={
                "org_id": ORG_A,
                "monitor_id": None,
                "monitor_ids": ["m1", "m2"],
                "incident_id": created["incident"]["incident_id"],
                "status": "investigating",
            },
        ),
    ]


def test_updates_publish_updated_then_resolved(
    client: TestClient, clock: Clock, repository: IncidentRepository, bus: InMemoryEventPublisher
) -> None:
    """A non-resolving update publishes `incident.updated`, the resolving one `incident.resolved`."""
    incident = _monitor_incident(repository, clock.now)

    assert _post(client, incident.incident_id, "identified", 1).status_code == 201
    assert _post(client, incident.incident_id, "resolved", 2).status_code == 201

    assert [(event.detail_type, event.detail["status"]) for event in bus.published] == [
        ("incident.updated", "identified"),
        ("incident.resolved", "resolved"),
    ]
    assert all(event.detail["monitor_ids"] == ["mon1"] for event in bus.published)
    assert all(event.detail["monitor_id"] == "mon1" for event in bus.published)


@pytest.mark.usefixtures("clock")
def test_a_refused_update_publishes_nothing(client: TestClient, bus: InMemoryEventPublisher) -> None:
    """A stale version is refused before anything is stored, so nothing reaches the bus."""
    created = _declare(client)
    bus.published.clear()

    assert _post(client, created["incident"]["incident_id"], "identified", 7).status_code == 409

    assert bus.published == []
