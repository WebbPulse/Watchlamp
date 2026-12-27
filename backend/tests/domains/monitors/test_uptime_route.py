"""`GET /v1/monitors/{monitor_id}/uptime`, exercised through HTTP against the mocked table."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from app.domains.monitors.router import get_today
from app.domains.statuspages.rollups import RollupRepository, rollup_repository
from app.settings import get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from fastapi.testclient import TestClient

    from app.domains.monitors.repository import MonitorRepository

    Create = Callable[..., dict[str, Any]]

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
TODAY = date(2026, 12, 9)
NOON = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def today(client: TestClient) -> Iterator[None]:
    """Pin the route's current day.

    Args:
        client: The test client whose app is overridden.

    Yields:
        Nothing.
    """
    app: Any = client.app
    app.dependency_overrides[get_today] = lambda: TODAY
    yield
    app.dependency_overrides.pop(get_today, None)


@pytest.fixture
def rollups(repository: MonitorRepository) -> RollupRepository:
    """Return the rollup repository over the mocked table.

    Args:
        repository: The monitor repository, requested so the table exists.

    Returns:
        The repository.
    """
    _ = repository
    return rollup_repository(get_settings())


@pytest.fixture
def monitor_id(create: Create) -> str:
    """Create a monitor in org A.

    Args:
        create: The monitor creation helper.

    Returns:
        The monitor's id.
    """
    created: str = create()["monitor_id"]
    return created


def test_each_day_is_served_oldest_first_with_today_partial(
    client: TestClient, rollups: RollupRepository, monitor_id: str
) -> None:
    """A day without checks is present with nulls, never a perfect uptime."""
    yesterday = NOON - timedelta(days=1)
    for minute, failed in enumerate([False, False, True]):
        rollups.record(ORG_A, monitor_id, yesterday + timedelta(minutes=minute), failed=failed, latency_ms=250.0)
    rollups.record(ORG_A, monitor_id, NOON, failed=False)

    response = client.get(f"/v1/monitors/{monitor_id}/uptime", params={"days": 3}, headers=A)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "days": [
            {
                "day": "2026-12-07",
                "partial": False,
                "checks": 0,
                "failures": 0,
                "uptime": None,
                "response_samples": 0,
                "response_p50_ms": None,
                "response_p95_ms": None,
            },
            {
                "day": "2026-12-08",
                "partial": False,
                "checks": 3,
                "failures": 1,
                "uptime": 66.66,
                "response_samples": 3,
                "response_p50_ms": 250.0,
                "response_p95_ms": 295.0,
            },
            {
                "day": "2026-12-09",
                "partial": True,
                "checks": 1,
                "failures": 0,
                "uptime": 100.0,
                "response_samples": 0,
                "response_p50_ms": None,
                "response_p95_ms": None,
            },
        ]
    }


def test_the_window_defaults_to_ninety_days(client: TestClient, monitor_id: str) -> None:
    """A new monitor answers every day of the default window."""
    days = client.get(f"/v1/monitors/{monitor_id}/uptime", headers=A).json()["days"]

    assert (len(days), days[0]["day"], days[-1]["day"]) == (90, "2026-09-11", "2026-12-09")
    assert [day["partial"] for day in days] == [False] * 89 + [True]
    assert {day["uptime"] for day in days} == {None}


@pytest.mark.parametrize("days", ["0", "91", "week"])
def test_a_window_out_of_range_is_refused(client: TestClient, monitor_id: str, days: str) -> None:
    """Only 1 to 90 days can be asked for, which bounds what one request reads."""
    assert client.get(f"/v1/monitors/{monitor_id}/uptime", params={"days": days}, headers=A).status_code == 422


def test_another_orgs_monitor_is_not_found(client: TestClient, rollups: RollupRepository, monitor_id: str) -> None:
    """Another org gets the same 404 as for an id that does not exist."""
    rollups.record(ORG_A, monitor_id, NOON, failed=False, latency_ms=250.0)

    foreign = client.get(f"/v1/monitors/{monitor_id}/uptime", headers=B)
    unknown = client.get("/v1/monitors/missing/uptime", headers=B)

    assert (foreign.status_code, unknown.status_code) == (404, 404)
    assert foreign.json()["error_code"] == unknown.json()["error_code"] == "NOT_FOUND"


def test_a_request_without_a_verified_identity_is_refused(client: TestClient, monitor_id: str) -> None:
    """No credential reads nothing."""
    assert client.get(f"/v1/monitors/{monitor_id}/uptime").status_code == 401
