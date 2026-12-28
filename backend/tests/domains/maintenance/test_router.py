"""The `/v1/maintenance` API, exercised through HTTP against the mocked table."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from app.domains.maintenance.repository import MaintenanceRepository, maintenance_repository
from app.domains.maintenance.router import get_clock
from app.domains.maintenance.suppression import is_suppressed
from app.settings import get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def iso(minutes: int) -> str:
    """Return the ISO time `minutes` after T0.

    Args:
        minutes: Minutes after T0.

    Returns:
        The timestamp, `Z`-suffixed.
    """
    return (T0 + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


@pytest.fixture
def repository(table: Table, client: TestClient) -> Iterator[MaintenanceRepository]:
    """Return the maintenance repository over the mocked table, with the clock pinned to T0.

    Args:
        table: The created single table.
        client: The test client whose clock is pinned.

    Yields:
        The repository.
    """
    _ = table
    app: Any = client.app
    app.dependency_overrides[get_clock] = lambda: T0
    yield maintenance_repository(get_settings())
    app.dependency_overrides.pop(get_clock, None)


def _schedule(client: TestClient, headers: dict[str, str] = A, **overrides: object) -> dict[str, Any]:
    """Schedule a window and assert it succeeded.

    Args:
        client: The test client.
        headers: The caller's credential.
        overrides: Body fields to replace.

    Returns:
        The scheduled window.
    """
    body: dict[str, Any] = {
        "title": "Database upgrade",
        "description": "Brief read-only period.",
        "starts_at": iso(60),
        "ends_at": iso(120),
        "components": ["m1", "m2"],
    }
    body.update(overrides)
    response = client.post("/v1/maintenance", json=body, headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


@pytest.mark.usefixtures("repository")
def test_schedule_then_read_round_trips(client: TestClient) -> None:
    """A scheduled window reads back identically, version 1, in the caller's org."""
    created = _schedule(client)

    assert created["org_id"] == ORG_A
    assert created["version"] == 1
    assert created["components"] == ["m1", "m2"]
    assert client.get(f"/v1/maintenance/{created['maintenance_id']}", headers=A).json() == created


@pytest.mark.usefixtures("repository")
@pytest.mark.parametrize(
    "description",
    [
        'R&D\'s "checkout" & <search>',
        "<script>alert(1)</script>",
        "Already written as &lt;b&gt; &amp;amp;",
        "[click](javascript:alert(1)) or <https://example.com/?a=1&b=2>",
    ],
)
def test_a_description_read_back_and_saved_is_unchanged(client: TestClient, description: str) -> None:
    """The API stores what was written, so any number of read-then-save rounds changes nothing."""
    window = _schedule(client, description=description)
    url = f"/v1/maintenance/{window['maintenance_id']}"
    assert window["description"] == description

    for _ in range(2):
        read = client.get(url, headers=A).json()
        saved = client.patch(url, json={"version": read["version"], "description": read["description"]}, headers=A)
        assert saved.status_code == 200, saved.text

    assert client.get(url, headers=A).json()["description"] == description


@pytest.mark.usefixtures("repository")
def test_invalid_windows_are_refused(client: TestClient) -> None:
    """A window that ends before it starts, or covers nothing, is a 422."""
    inverted = client.post(
        "/v1/maintenance",
        json={"title": "t", "starts_at": iso(10), "ends_at": iso(5), "components": ["m1"]},
        headers=A,
    )
    empty = client.post(
        "/v1/maintenance",
        json={"title": "t", "starts_at": iso(0), "ends_at": iso(5), "components": []},
        headers=A,
    )

    assert inverted.status_code == 422
    assert empty.status_code == 422


@pytest.mark.usefixtures("repository")
def test_patch_moves_a_window_under_optimistic_concurrency(client: TestClient) -> None:
    """A PATCH at the current version applies; a stale one or one leaving an empty window is refused."""
    created = _schedule(client)
    url = f"/v1/maintenance/{created['maintenance_id']}"

    moved = client.patch(url, json={"version": 1, "ends_at": iso(180), "components": ["m3"]}, headers=A)
    stale = client.patch(url, json={"version": 1, "title": "x"}, headers=A)
    inverted = client.patch(url, json={"version": 2, "starts_at": iso(200)}, headers=A)

    assert moved.status_code == 200, moved.text
    assert moved.json()["ends_at"] == iso(180)
    assert moved.json()["components"] == ["m3"]
    assert moved.json()["version"] == 2
    assert stale.status_code == 409
    assert inverted.status_code == 422
    assert inverted.json()["error_code"] == "INVALID_WINDOW"


@pytest.mark.usefixtures("repository")
def test_delete_cancels_a_window(client: TestClient) -> None:
    """A deleted window is gone, and deleting it again is a 404."""
    url = f"/v1/maintenance/{_schedule(client)['maintenance_id']}"

    assert client.delete(url, headers=A).status_code == 204
    assert client.get(url, headers=A).status_code == 404
    assert client.delete(url, headers=A).status_code == 404


@pytest.mark.usefixtures("repository")
def test_another_orgs_window_is_not_found(client: TestClient) -> None:
    """A window id from another org cannot be read, changed or deleted, and does not list."""
    url = f"/v1/maintenance/{_schedule(client)['maintenance_id']}"

    assert client.get(url, headers=B).status_code == 404
    assert client.patch(url, json={"version": 1, "title": "x"}, headers=B).status_code == 404
    assert client.delete(url, headers=B).status_code == 404
    assert client.get("/v1/maintenance", headers=B).json()["items"] == []
    assert client.get(url, headers=A).status_code == 200


def test_stored_windows_drive_suppression(client: TestClient, repository: MaintenanceRepository) -> None:
    """The windows the API stores are the ones the suppression check reads, per org."""
    _schedule(client)
    _schedule(client, headers=B, components=["b1"])
    windows = repository.all_for(ORG_A)

    assert is_suppressed(windows, "m1", T0 + timedelta(minutes=90))
    assert not is_suppressed(windows, "m1", T0 + timedelta(minutes=150))
    assert not is_suppressed(windows, "b1", T0 + timedelta(minutes=90))


@pytest.mark.usefixtures("repository")
def test_windows_page_with_an_org_scoped_cursor(client: TestClient) -> None:
    """Listing pages through every window, and another org's cursor is refused."""
    for index in range(3):
        _schedule(client, title=f"Window {index}")

    first = client.get("/v1/maintenance", params={"limit": 2}, headers=A).json()
    second = client.get("/v1/maintenance", params={"limit": 2, "cursor": first["next_cursor"]}, headers=A).json()

    assert len(first["items"]) + len(second["items"]) == 3
    assert (first["total"], first["total_is_lower_bound"]) == (3, False)
    assert second["next_cursor"] is None
    assert second["total"] is None
    assert client.get("/v1/maintenance", params={"cursor": first["next_cursor"]}, headers=B).status_code == 400
