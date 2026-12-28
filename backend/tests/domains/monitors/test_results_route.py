"""`GET /v1/monitors/{monitor_id}/results`, exercised through HTTP against the mocked table."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from app.domains.checks.models import CheckResult, Timings
from app.domains.checks.results import MAX_PAGE_READS, ResultRepository, StoredCheckResult
from app.settings import get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi.testclient import TestClient

    from app.domains.checks.models import Outcome
    from app.domains.monitors.repository import MonitorRepository

    Create = Callable[..., dict[str, Any]]

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


@pytest.fixture
def results(repository: MonitorRepository) -> ResultRepository:
    """Return the result repository over the mocked table.

    Args:
        repository: The monitor repository, requested so the table exists.

    Returns:
        The repository.
    """
    _ = repository
    settings = get_settings()
    return ResultRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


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


def record(  # noqa: PLR0913
    results: ResultRepository,
    monitor_id: str,
    minute: int,
    *,
    outcome: Outcome = "up",
    region: str = "us-west-2",
    is_confirmation: bool = False,
) -> None:
    """Store one org A result.

    Args:
        results: The result repository.
        monitor_id: The monitor.
        minute: Minutes after `T0` the check ran.
        outcome: What the check found.
        region: The region it ran from.
        is_confirmation: True for a confirmation.
    """
    down = outcome == "down"
    result = CheckResult(
        outcome=outcome,
        status_code=503 if down else 200,
        latency_ms=12.5,
        timings=Timings(dns_ms=1.5, ttfb_ms=10.0),
        error_kind="status_mismatch" if down else None,
        error_detail="detail-s3cret" if down else None,
        final_url="https://example.com/?token=url-s3cret",
        region=region,
        checked_at=T0 + timedelta(minutes=minute),
    )
    stored = StoredCheckResult(
        monitor_id=monitor_id, result=result, is_confirmation=is_confirmation, in_maintenance=False
    )
    assert results.record(ORG_A, stored) is True


def read(client: TestClient, monitor_id: str, **params: str | int) -> dict[str, Any]:
    """Read one page of a monitor's results as org A.

    Args:
        client: The test client.
        monitor_id: The monitor.
        params: The query parameters.

    Returns:
        The page's JSON.
    """
    response = client.get(f"/v1/monitors/{monitor_id}/results", params=params, headers=A)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def minutes(body: dict[str, Any]) -> list[int]:
    """Return when each listed check ran, in minutes after `T0`.

    Args:
        body: The page's JSON.

    Returns:
        The minutes, in listing order.
    """
    return [int((datetime.fromisoformat(item["checked_at"]) - T0) / timedelta(minutes=1)) for item in body["items"]]


def test_a_result_is_served_without_its_detail_or_url(
    client: TestClient, results: ResultRepository, monitor_id: str
) -> None:
    """An entry holds what the check found, never the error text or the final URL."""
    record(results, monitor_id, 0, outcome="down", region="us-east-1", is_confirmation=True)

    body = read(client, monitor_id)

    assert body == {
        "items": [
            {
                "checked_at": "2026-12-09T12:00:00Z",
                "region": "us-east-1",
                "role": "confirmation",
                "outcome": "down",
                "status_code": 503,
                "latency_ms": 12.5,
                "timings": {"dns_ms": 1.5, "connect_ms": None, "tls_ms": None, "ttfb_ms": 10.0},
                "error_kind": "status_mismatch",
                "in_maintenance": False,
            }
        ],
        "next_cursor": None,
        "total": 1,
        "total_is_lower_bound": False,
    }


def test_results_page_newest_first_to_the_last_page(
    client: TestClient, results: ResultRepository, monitor_id: str
) -> None:
    """Pages walk back in time with no gap, and only the first carries the total."""
    for minute in (2, 0, 4, 1, 3):
        record(results, monitor_id, minute)

    first = read(client, monitor_id, limit=3)
    last = read(client, monitor_id, limit=3, cursor=first["next_cursor"])

    assert (minutes(first), first["total"]) == ([4, 3, 2], 5)
    assert (minutes(last), last["total"], last["next_cursor"]) == ([1, 0], None, None)


def test_a_monitor_never_checked_lists_a_zero_total(client: TestClient, monitor_id: str) -> None:
    """A monitor with no results answers an empty, exact page."""
    assert read(client, monitor_id) == {
        "items": [],
        "next_cursor": None,
        "total": 0,
        "total_is_lower_bound": False,
    }


def test_the_total_can_be_declined(client: TestClient, results: ResultRepository, monitor_id: str) -> None:
    """`include_total=false` skips the count."""
    record(results, monitor_id, 0)

    assert read(client, monitor_id, include_total="false")["total"] is None


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"outcome": "up"}, [3, 0]),
        ({"outcome": "down"}, [2]),
        ({"outcome": "degraded"}, [1]),
        ({"region": "us-east-1"}, [3, 2]),
        ({"outcome": "up", "region": "us-east-1"}, [3]),
        ({"from": "2026-12-09T12:01:00Z"}, [3, 2, 1]),
        ({"to": "2026-12-09T12:01:00Z"}, [1, 0]),
        ({"from": "2026-12-09T12:01:00Z", "to": "2026-12-09T12:02:00Z"}, [2, 1]),
        ({"from": "2026-12-09T14:01:00+02:00", "to": "2026-12-09T14:02:00+02:00"}, [2, 1]),
        ({"outcome": "up", "to": "2026-12-09T12:02:00Z"}, [0]),
    ],
)
def test_filters_and_the_window_narrow_the_list(
    client: TestClient,
    results: ResultRepository,
    monitor_id: str,
    params: dict[str, str],
    expected: list[int],
) -> None:
    """Each filter and window bound keeps only its matches, bounds included, and counts them."""
    record(results, monitor_id, 0)
    record(results, monitor_id, 1, outcome="degraded")
    record(results, monitor_id, 2, outcome="down", region="us-east-1")
    record(results, monitor_id, 3, region="us-east-1")

    body = read(client, monitor_id, **params)

    assert (minutes(body), body["total"]) == (expected, len(expected))


def test_a_sparse_filter_stops_reading_and_resumes(
    client: TestClient, results: ResultRepository, monitor_id: str
) -> None:
    """A filtered page gives up after its read budget with a cursor that still finds the match."""
    record(results, monitor_id, 0, outcome="down")
    for minute in range(1, MAX_PAGE_READS + 1):
        record(results, monitor_id, minute)

    first = read(client, monitor_id, outcome="down", limit=1)
    second = read(client, monitor_id, outcome="down", limit=1, cursor=first["next_cursor"])

    assert first["items"] == []
    assert first["next_cursor"] is not None
    assert minutes(second) == [0]


@pytest.mark.parametrize(
    "params",
    [
        {"outcome": "broken"},
        {"region": "US West"},
        {"from": "2026-12-09T12:00:00"},
        {"from": "2026-12-09T12:01:00Z", "to": "2026-12-09T12:00:00Z"},
        {"limit": "0"},
        {"limit": "101"},
    ],
)
def test_bad_parameters_are_refused(client: TestClient, monitor_id: str, params: dict[str, str]) -> None:
    """An unknown outcome, a malformed region, a naive or reversed window and a bad limit answer 422."""
    response = client.get(f"/v1/monitors/{monitor_id}/results", params=params, headers=A)

    assert response.status_code == 422, response.text


def test_a_cursor_only_resumes_the_list_it_came_from(
    client: TestClient, results: ResultRepository, monitor_id: str, create: Create
) -> None:
    """A cursor is refused for another monitor, window or filter."""
    for minute in range(2):
        record(results, monitor_id, minute)
    cursor = read(client, monitor_id, limit=1)["next_cursor"]
    other = create()["monitor_id"]

    refused = [
        client.get(f"/v1/monitors/{target}/results", params={"cursor": cursor, **params}, headers=A).status_code
        for target, params in (
            (other, {}),
            (monitor_id, {"from": "2026-12-09T12:00:00Z"}),
            (monitor_id, {"outcome": "up"}),
        )
    ]

    assert cursor is not None
    assert refused == [400, 400, 400]


def test_another_orgs_monitor_is_not_found(client: TestClient, results: ResultRepository, monitor_id: str) -> None:
    """Another org gets the same 404 as for an id that does not exist."""
    record(results, monitor_id, 0)

    foreign = client.get(f"/v1/monitors/{monitor_id}/results", headers=B)
    unknown = client.get("/v1/monitors/missing/results", headers=B)

    assert (foreign.status_code, unknown.status_code) == (404, 404)
    assert foreign.json()["error_code"] == unknown.json()["error_code"] == "NOT_FOUND"
