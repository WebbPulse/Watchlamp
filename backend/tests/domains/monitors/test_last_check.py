"""A monitor's last check, recorded by the check engine and read back through `/v1/monitors`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.domains.checks.models import CheckResult, Outcome, Timings
from app.domains.monitors.repository import MonitorRepository
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest
    from fastapi.testclient import TestClient
    from webbpulse.dynamodb import Page

    Create = Callable[..., dict[str, Any]]

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
NO_CHECK: dict[str, object] = {"last_checked_at": None, "last_outcome": None, "last_response_ms": None}


def check(outcome: Outcome = "up", *, seconds: int = 0, latency_ms: float = 123.4) -> CheckResult:
    """Build a primary check result.

    Args:
        outcome: What the check found.
        seconds: Seconds after T0 it ran.
        latency_ms: Its total response time.

    Returns:
        The result.
    """
    return CheckResult(
        outcome=outcome,
        status_code=200 if outcome != "down" else 503,
        latency_ms=latency_ms,
        timings=Timings(),
        error_kind=None if outcome != "down" else "status_mismatch",
        error_detail=None,
        final_url="https://example.com/",
        region="us-west-2",
        checked_at=T0 + timedelta(seconds=seconds),
    )


def last_check(body: dict[str, Any]) -> dict[str, object]:
    """Pick a monitor body's last-check fields.

    Args:
        body: A monitor as the API returned it.

    Returns:
        Its three last-check fields.
    """
    return {name: body[name] for name in NO_CHECK}


def test_a_monitor_never_checked_answers_nulls(client: TestClient, create: Create) -> None:
    """Before its first check a monitor reports no last check on the detail or the list."""
    monitor_id = create()["monitor_id"]

    detail = client.get(f"/v1/monitors/{monitor_id}", headers=A).json()
    listed = client.get("/v1/monitors", headers=A).json()["items"]

    assert last_check(detail) == NO_CHECK
    assert [last_check(item) for item in listed] == [NO_CHECK]


def test_a_recorded_check_shows_on_the_detail_and_the_list(
    client: TestClient, create: Create, repository: MonitorRepository
) -> None:
    """A check's time, outcome and total response time come back on both reads."""
    monitor_id = create()["monitor_id"]

    assert repository.record_last_check(ORG_A, monitor_id, check("down", seconds=5, latency_ms=812.6))

    expected = {"last_checked_at": "2026-12-09T12:00:05.000000Z", "last_outcome": "down", "last_response_ms": 813}
    assert last_check(client.get(f"/v1/monitors/{monitor_id}", headers=A).json()) == expected
    assert [last_check(item) for item in client.get("/v1/monitors", headers=A).json()["items"]] == [expected]


def test_a_late_check_does_not_replace_a_newer_one(
    client: TestClient, create: Create, repository: MonitorRepository
) -> None:
    """A result that ran before the recorded one leaves the newer check in place."""
    monitor_id = create()["monitor_id"]
    assert repository.record_last_check(ORG_A, monitor_id, check("up", seconds=60, latency_ms=40))

    assert not repository.record_last_check(ORG_A, monitor_id, check("down", seconds=30))

    body = client.get(f"/v1/monitors/{monitor_id}", headers=A).json()
    assert last_check(body) == {
        "last_checked_at": "2026-12-09T12:01:00.000000Z",
        "last_outcome": "up",
        "last_response_ms": 40,
    }


def test_a_check_after_delete_does_not_bring_the_monitor_back(
    client: TestClient, create: Create, repository: MonitorRepository
) -> None:
    """Recording a check on a deleted monitor writes nothing."""
    monitor_id = create()["monitor_id"]
    assert client.delete(f"/v1/monitors/{monitor_id}", headers=A).status_code == 204

    assert not repository.record_last_check(ORG_A, monitor_id, check())
    assert repository.find(ORG_A, monitor_id) is None


def test_an_edit_keeps_the_last_check(client: TestClient, create: Create, repository: MonitorRepository) -> None:
    """Changing a monitor through the API carries its recorded check over."""
    monitor_id = create()["monitor_id"]
    repository.record_last_check(ORG_A, monitor_id, check(seconds=5))

    response = client.patch(f"/v1/monitors/{monitor_id}", json={"version": 1, "name": "Renamed"}, headers=A)

    assert response.status_code == 200
    assert response.json()["last_checked_at"] == "2026-12-09T12:00:05.000000Z"
    assert client.get(f"/v1/monitors/{monitor_id}", headers=A).json()["last_outcome"] == "up"


def test_another_orgs_check_is_not_recorded_on_this_org(
    client: TestClient, create: Create, repository: MonitorRepository
) -> None:
    """A check recorded under another org reaches no monitor of this one."""
    monitor_id = create()["monitor_id"]

    assert not repository.record_last_check(ORG_B, monitor_id, check())
    assert last_check(client.get(f"/v1/monitors/{monitor_id}", headers=A).json()) == NO_CHECK


def test_the_list_reads_last_checks_in_one_query_per_page(
    client: TestClient, create: Create, repository: MonitorRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every monitor's last check comes from the page's own query, never one read per monitor."""
    for index in range(3):
        monitor_id = create(name=f"m{index}")["monitor_id"]
        repository.record_last_check(ORG_A, monitor_id, check(seconds=index))
    queries: list[object] = []
    real_query = MonitorRepository.query

    def counted_query(self: MonitorRepository, key_condition: object, **kwargs: Any) -> Page:
        """Count a query, then run it.

        Args:
            self: The repository.
            key_condition: The query's key condition.
            kwargs: The query's other arguments.

        Returns:
            The query's page.
        """
        queries.append(key_condition)
        return real_query(self, key_condition, **kwargs)

    monkeypatch.setattr(MonitorRepository, "query", counted_query)

    body = client.get("/v1/monitors", headers=A).json()

    assert len(queries) == 1
    assert all(item["last_checked_at"] is not None for item in body["items"])
