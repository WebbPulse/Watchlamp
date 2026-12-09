"""The `/v1/incidents` API, exercised through HTTP against the mocked table."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest

from app.domains.incidents.records import Incident
from app.domains.incidents.repository import IncidentRepository, incident_key, incident_repository
from app.domains.incidents.router import get_clock
from app.settings import get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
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
    assert second["next_cursor"] is None
    assert stolen.status_code == 400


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
