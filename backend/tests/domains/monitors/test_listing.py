"""The order of `GET /v1/monitors`: problems first, stable across cursor pages."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from webbpulse.dynamodb import BATCH_GET_LIMIT, encode_start_key

from app.domains.checks.models import CheckConfig, CheckResult, Outcome, Timings
from app.domains.incidents.engine import MonitoredCheck, incident_engine
from app.domains.incidents.models import MonitorState
from app.domains.incidents.repository import IncidentRepository, incident_repository, monitor_state_key
from app.settings import get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from fastapi.testclient import TestClient

    from app.domains.incidents.models import MonitorHealth, RequestConfirmation
    from app.domains.monitors.repository import MonitorRepository

    Create = Callable[..., dict[str, Any]]

A = auth_headers(ORG_A)
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
LONGEST_NAME = 200


def check(outcome: Outcome, minute: int = 0, *, region: str = "us-west-2") -> CheckResult:
    """Build a check result.

    Args:
        outcome: What the check found.
        minute: Minutes after T0 it ran.
        region: The region it ran from.

    Returns:
        The result.
    """
    return CheckResult(
        outcome=outcome,
        status_code=503 if outcome == "down" else 200,
        latency_ms=100,
        timings=Timings(),
        error_kind="status_mismatch" if outcome == "down" else None,
        error_detail=None,
        final_url="https://example.com/",
        region=region,
        checked_at=T0 + timedelta(minutes=minute),
    )


class AgreeingConfirmer:
    """A second region that sees every failure too."""

    async def confirm(self, target: MonitoredCheck, request: RequestConfirmation) -> CheckResult | None:
        """Confirm the failure.

        Args:
            target: The monitor.
            request: The failure to confirm.

        Returns:
            A failing result just after the one being confirmed.
        """
        _ = target
        confirmed = check("down", region="us-east-1")
        return confirmed.model_copy(update={"checked_at": request.observed_at + timedelta(seconds=1)})


@pytest.fixture
def anyio_backend() -> str:
    """Run the async tests on asyncio.

    Returns:
        The backend name.
    """
    return "asyncio"


@pytest.fixture
def incidents(repository: MonitorRepository) -> IncidentRepository:
    """Return the incident repository over the same mocked table.

    Args:
        repository: The monitor repository, requested so the table exists.

    Returns:
        The incident repository.
    """
    _ = repository
    return incident_repository(get_settings())


def record_health(
    incidents: IncidentRepository, monitor_id: str, health: MonitorHealth, *, degraded: bool = False
) -> None:
    """Store a monitor's health as the check engine does.

    Args:
        incidents: The incident repository.
        monitor_id: The monitor.
        health: The health to store.
        degraded: Whether its latest passing check was slow.
    """
    version = incidents.monitor_state(ORG_A, monitor_id).version
    state = MonitorState(org_id=ORG_A, monitor_id=monitor_id, health=health, degraded=degraded)
    incidents.commit([incidents.state_action(state, expected_version=version)])


def read(client: TestClient, **params: str | int) -> dict[str, Any]:
    """Read one page of org A's list.

    Args:
        client: The test client.
        params: The query parameters.

    Returns:
        The page.
    """
    response = client.get("/v1/monitors", params=params, headers=A)
    assert response.status_code == 200, response.text
    page: dict[str, Any] = response.json()
    return page


def walk(client: TestClient, limit: int) -> list[list[tuple[str, str]]]:
    """Follow the cursor to the end of org A's list.

    Args:
        client: The test client.
        limit: The page size.

    Returns:
        Each page as its monitors' names and states.
    """
    page = read(client, limit=limit)
    pages = [labels(page["items"])]
    while page["next_cursor"] is not None:
        page = read(client, limit=limit, cursor=page["next_cursor"])
        pages.append(labels(page["items"]))
    return pages


def labels(items: Sequence[dict[str, Any]]) -> list[tuple[str, str]]:
    """Pick each monitor's name and state.

    Args:
        items: The monitors as the API returned them.

    Returns:
        The pairs, in order.
    """
    return [(item["name"], item["state"]) for item in items]


@pytest.mark.parametrize("limit", [1, 2, 3, 100])
def test_every_page_size_lists_problems_first_then_by_name(
    client: TestClient, create: Create, repository: MonitorRepository, incidents: IncidentRepository, limit: int
) -> None:
    """Down, degraded, up, then paused and waiting, by name without case, whatever the page size."""
    create(name="alpha paused", paused=True)
    create(name="Beta waiting")
    for name in ("delta up", "Charlie up"):
        repository.record_last_check(ORG_A, create(name=name)["monitor_id"], check("up"))
    record_health(incidents, create(name="echo slow")["monitor_id"], "up", degraded=True)
    record_health(incidents, create(name="zulu down")["monitor_id"], "down")
    record_health(incidents, create(name="Yankee down")["monitor_id"], "down")

    pages = walk(client, limit)

    assert [entry for page in pages for entry in page] == [
        ("Yankee down", "down"),
        ("zulu down", "down"),
        ("echo slow", "degraded"),
        ("Charlie up", "up"),
        ("delta up", "up"),
        ("alpha paused", "paused"),
        ("Beta waiting", "pending"),
    ]
    assert all(len(page) == limit for page in pages[:-1])


def test_equal_names_across_a_page_boundary_are_each_listed_once(client: TestClient, create: Create) -> None:
    """Monitors sharing a name are told apart by id, so a boundary between them drops neither."""
    created = {create(name="same")["monitor_id"] for _ in range(3)}

    first = read(client, limit=1)
    second = read(client, limit=1, cursor=first["next_cursor"])
    third = read(client, limit=1, cursor=second["next_cursor"])

    assert {page["items"][0]["monitor_id"] for page in (first, second, third)} == created
    assert third["next_cursor"] is None


@pytest.mark.anyio
async def test_a_confirmed_outage_moves_a_monitor_to_the_first_page_and_recovery_moves_it_back(
    client: TestClient, create: Create
) -> None:
    """A monitor on the last page leads the list once the engine confirms it down, until it recovers."""
    engine = incident_engine(get_settings(), AgreeingConfirmer())
    targets = {
        name: MonitoredCheck(
            org_id=ORG_A,
            monitor_id=body["monitor_id"],
            threshold=body["threshold"],
            check=CheckConfig.model_validate(body["check"]),
        )
        for name in ("a", "b", "c")
        for body in [create(name=name)]
    }
    for target in targets.values():
        await engine.observe(target, check("up"), is_confirmation=False)
    before = walk(client, 2)

    await engine.observe(targets["c"], check("down", 1), is_confirmation=False)
    during = read(client, limit=2)
    detail = client.get(f"/v1/monitors/{targets['c'].monitor_id}", headers=A).json()
    await engine.observe(targets["c"], check("degraded", 2), is_confirmation=False)
    slow = read(client, limit=2)
    await engine.observe(targets["c"], check("up", 3), is_confirmation=False)

    assert before == [[("a", "up"), ("b", "up")], [("c", "up")]]
    assert labels(during["items"]) == [("c", "down"), ("a", "up")]
    assert during["total"] == 3
    assert detail["state"] == "down"
    assert labels(slow["items"]) == [("c", "degraded"), ("a", "up")]
    assert walk(client, 2) == before


def test_a_transition_between_pages_neither_repeats_nor_drops_the_others(
    client: TestClient, create: Create, incidents: IncidentRepository
) -> None:
    """A monitor going down mid-walk leaves the rest in place and leads the next first page."""
    ids = {name: create(name=name)["monitor_id"] for name in ("a", "b", "c", "d", "e")}
    first = read(client, limit=2)

    record_health(incidents, ids["d"], "down")
    rest = read(client, limit=5, cursor=first["next_cursor"])

    assert [item["name"] for item in first["items"]] == ["a", "b"]
    assert [item["name"] for item in rest["items"]] == ["c", "e"]
    assert labels(read(client, limit=2)["items"])[0] == ("d", "down")


def test_a_deleted_boundary_monitor_does_not_break_the_cursor(client: TestClient, create: Create) -> None:
    """The cursor is a position, so the walk goes on after the monitor it names is gone."""
    ids = {name: create(name=name)["monitor_id"] for name in ("a", "b", "c")}
    first = read(client, limit=2)
    assert client.delete(f"/v1/monitors/{ids['b']}", headers=A).status_code == 204

    assert [item["name"] for item in read(client, cursor=first["next_cursor"])["items"]] == ["c"]


def test_a_failure_awaiting_confirmation_is_not_down(
    client: TestClient, create: Create, incidents: IncidentRepository
) -> None:
    """One region's failure reads as up until the second region agrees."""
    record_health(incidents, create(name="a")["monitor_id"], "failing")

    assert labels(read(client)["items"]) == [("a", "up")]


def test_pausing_a_down_monitor_takes_it_out_of_the_problems(
    client: TestClient, create: Create, incidents: IncidentRepository
) -> None:
    """A paused monitor sorts last whatever its health, and resumes at its last known health."""
    monitor_id = create(name="a")["monitor_id"]
    create(name="b")
    record_health(incidents, monitor_id, "down")
    path = f"/v1/monitors/{monitor_id}"

    paused = client.patch(path, json={"version": 1, "paused": True}, headers=A).json()
    assert paused["state"] == "paused"
    resumed = client.patch(path, json={"version": 2, "paused": False}, headers=A).json()

    assert resumed["state"] == "down"
    assert labels(read(client)["items"]) == [("a", "down"), ("b", "pending")]


def test_another_orgs_health_never_reaches_this_orgs_list(
    client: TestClient, create: Create, incidents: IncidentRepository
) -> None:
    """Health stored under another org, even for the same monitor id, changes nothing here."""
    monitor_id = create(name="a")["monitor_id"]
    foreign = MonitorState(org_id=ORG_B, monitor_id=monitor_id, health="down")
    incidents.commit([incidents.state_action(foreign, expected_version=0)])

    assert labels(read(client)["items"]) == [("a", "pending")]


def test_deleting_a_monitor_deletes_its_health(
    client: TestClient, create: Create, incidents: IncidentRepository
) -> None:
    """The delete takes the health item with it, and leaves another monitor's alone."""
    dropped, kept = create(name="a")["monitor_id"], create(name="b")["monitor_id"]
    for monitor_id in (dropped, kept):
        record_health(incidents, monitor_id, "down")

    assert client.delete(f"/v1/monitors/{dropped}", headers=A).status_code == 204

    assert incidents.get(monitor_state_key(ORG_A, dropped)) is None
    assert labels(read(client)["items"]) == [("b", "down")]


def test_health_left_by_a_deleted_monitor_is_never_read(
    client: TestClient, create: Create, incidents: IncidentRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The list asks for the health of the org's existing monitors only, by key, never by query."""
    deleted, kept = create(name="a")["monitor_id"], create(name="b")["monitor_id"]
    assert client.delete(f"/v1/monitors/{deleted}", headers=A).status_code == 204
    for monitor_id in (deleted, kept):
        record_health(incidents, monitor_id, "down")
    requested: list[Mapping[str, Any]] = []
    returned: list[dict[str, Any]] = []
    real_batch_get = IncidentRepository.batch_get

    def recorded_batch_get(
        self: IncidentRepository, keys: Sequence[Mapping[str, Any]], **kwargs: Any
    ) -> list[dict[str, Any]]:
        """Record a batch's keys and items around the real read.

        Args:
            self: The repository.
            keys: The keys read.
            kwargs: The read's other arguments.

        Returns:
            The items.
        """
        requested.extend(keys)
        assert kwargs["consistent"] is True
        items = real_batch_get(self, keys, **kwargs)
        returned.extend(items)
        return items

    def refused_query(self: IncidentRepository, key_condition: object, **kwargs: object) -> None:
        """Fail on any query for health.

        Args:
            self: The repository.
            key_condition: The query's key condition.
            kwargs: The query's other arguments.
        """
        _ = (self, key_condition, kwargs)
        pytest.fail("the list queried for health instead of reading it by key")

    monkeypatch.setattr(IncidentRepository, "batch_get", recorded_batch_get)
    monkeypatch.setattr(IncidentRepository, "query", refused_query)

    assert labels(read(client)["items"]) == [("b", "down")]
    assert requested == [monitor_state_key(ORG_A, kept)]
    assert [item["SK"] for item in returned] == [monitor_state_key(ORG_A, kept)["SK"]]


def test_health_is_read_past_one_batch(incidents: IncidentRepository) -> None:
    """An org with more monitors than one `BatchGetItem` takes still gets every state."""
    monitor_ids = [f"mon-{index}" for index in range(BATCH_GET_LIMIT + 1)]
    for monitor_id in monitor_ids:
        record_health(incidents, monitor_id, "down")

    assert set(incidents.monitor_states(ORG_A, monitor_ids)) == set(monitor_ids)


def test_a_cursor_minted_under_another_org_is_refused(client: TestClient, create: Create) -> None:
    """A well-formed position issued to one org answers 400 for another, never a page."""
    for name in ("a", "b"):
        create(ORG_B, name=name)
        create(name=name)
    issued = client.get("/v1/monitors", params={"limit": 1}, headers=auth_headers(ORG_B)).json()["next_cursor"]
    assert issued is not None

    response = client.get("/v1/monitors", params={"cursor": issued}, headers=A)

    assert response.status_code == 400
    assert response.json()["error_code"] == "INVALID_CURSOR"


def test_the_longest_name_still_fits_a_cursor(client: TestClient, create: Create) -> None:
    """A page ending on a name of the longest, widest characters hands out a usable cursor."""
    for _ in range(2):
        create(name="\N{POLICE CARS REVOLVING LIGHT}" * LONGEST_NAME)

    first = read(client, limit=1)

    assert len(read(client, limit=1, cursor=first["next_cursor"])["items"]) == 1


@pytest.mark.parametrize(
    "key",
    [
        {"PK": f"ORG#{ORG_A}", "SK": "MON#1"},
        {"rank": "9", "name": "a", "monitor_id": "1"},
        {"rank": "0", "name": 1, "monitor_id": "1"},
    ],
)
def test_a_cursor_holding_no_position_is_refused(
    client: TestClient, repository: MonitorRepository, key: dict[str, object]
) -> None:
    """A cursor from the old order, or one tampered with, answers 400 rather than a wrong page."""
    _ = repository
    response = client.get("/v1/monitors", params={"cursor": encode_start_key(key, scope=ORG_A)}, headers=A)

    assert response.status_code == 400
    assert response.json()["error_code"] == "INVALID_CURSOR"


@pytest.fixture
def one_of_each(create: Create, repository: MonitorRepository, incidents: IncidentRepository) -> None:
    """Give org A one monitor in every state.

    Args:
        create: Creates a monitor through the API.
        repository: The monitor repository.
        incidents: The incident repository.
    """
    create(name="Paused", paused=True)
    create(name="Pending")
    repository.record_last_check(ORG_A, create(name="Up")["monitor_id"], check("up"))
    record_health(incidents, create(name="Degraded")["monitor_id"], "up", degraded=True)
    record_health(incidents, create(name="Down")["monitor_id"], "down")


@pytest.mark.usefixtures("one_of_each")
@pytest.mark.parametrize(
    ("state", "names"),
    [
        ("down", ["Down"]),
        ("degraded", ["Degraded"]),
        ("up", ["Up"]),
        ("pending", ["Pending"]),
        ("paused", ["Paused"]),
        ("degraded,down", ["Down", "Degraded"]),
        ("paused,up,up", ["Up", "Paused"]),
    ],
)
def test_the_state_filter_lists_and_counts_only_those_states(client: TestClient, state: str, names: list[str]) -> None:
    """One state or several list only their monitors, in the usual order, with their exact total."""
    page = read(client, state=state)

    assert [item["name"] for item in page["items"]] == names
    assert (page["total"], page["total_is_lower_bound"]) == (len(names), False)


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("CHECKOUT", ["Checkout", "Payments"]),
        ("api.shop", ["Checkout"]),
        ("  payments  ", ["Payments"]),
        ("nothing like it", []),
    ],
)
def test_the_search_matches_a_name_or_a_url_without_case(
    client: TestClient, create: Create, text: str, names: list[str]
) -> None:
    """The text is found in the name, the URL's host or its path, and the total counts the matches."""
    create(name="Checkout", check={"url": "https://API.shop.example.com/health"})
    create(name="Payments", check={"url": "https://pay.example.com/checkout"})
    create(name="Docs", check={"url": "https://docs.example.com/"})

    page = read(client, q=text)

    assert [item["name"] for item in page["items"]] == names
    assert (page["total"], page["total_is_lower_bound"]) == (len(names), False)


@pytest.mark.usefixtures("one_of_each")
def test_the_state_and_the_search_apply_together(client: TestClient) -> None:
    """A monitor has to match both filters."""
    assert labels(read(client, state="up,down", q="down")["items"]) == [("Down", "down")]


def test_a_filtered_list_pages_through_every_match_once(
    client: TestClient, create: Create, incidents: IncidentRepository
) -> None:
    """The cursor walks only the matches, and the first page counts all of them."""
    for name in ("a", "b", "c"):
        record_health(incidents, create(name=name)["monitor_id"], "down")
        create(name=f"{name} waiting")

    first = read(client, state="down", limit=2)
    second = read(client, state="down", limit=2, cursor=first["next_cursor"])

    assert [item["name"] for item in first["items"] + second["items"]] == ["a", "b", "c"]
    assert first["total"] == 3
    assert second["total"] is None
    assert second["next_cursor"] is None


@pytest.mark.parametrize("params", [{}, {"state": "up"}, {"q": "a"}, {"state": "pending", "q": "b"}])
def test_a_cursor_resumes_only_the_filter_it_was_issued_for(
    client: TestClient, create: Create, params: dict[str, str]
) -> None:
    """A cursor sent with other filters answers 400 rather than a page of a different list."""
    for name in ("a", "ab"):
        create(name=name)
    issued = read(client, state="pending", q="a", limit=1)["next_cursor"]
    assert issued is not None

    response = client.get("/v1/monitors", params={**params, "cursor": issued}, headers=A)

    assert response.status_code == 400
    assert response.json()["error_code"] == "INVALID_CURSOR"


def test_a_cursor_survives_the_same_filter_written_differently(client: TestClient, create: Create) -> None:
    """The order of the states and the case of the text do not change which list a cursor resumes."""
    for name in ("a", "ab"):
        create(name=name)
    issued = read(client, state="up,pending", q="A", limit=1)["next_cursor"]

    assert labels(read(client, state="pending,up", q="a", cursor=issued)["items"]) == [("ab", "pending")]


def test_the_longest_search_still_fits_a_cursor(client: TestClient, create: Create) -> None:
    """A page of the longest, widest names found by the longest search hands out a usable cursor."""
    name = "\N{POLICE CARS REVOLVING LIGHT}" * LONGEST_NAME
    for _ in range(2):
        create(name=name)

    first = read(client, q=name, limit=1)

    assert len(read(client, q=name, limit=1, cursor=first["next_cursor"])["items"]) == 1


def test_another_orgs_matches_are_never_listed_or_counted(client: TestClient, create: Create) -> None:
    """A filter only ever narrows the caller's own list."""
    create(ORG_B, name="shared name")
    create(name="shared name")

    page = read(client, state="pending", q="shared")

    assert [item["org_id"] for item in page["items"]] == [ORG_A]
    assert page["total"] == 1


@pytest.mark.parametrize(
    "params", [{"state": "broken"}, {"state": ""}, {"state": "up,"}, {"q": ""}, {"q": "   "}, {"q": "x" * 201}]
)
def test_a_filter_the_list_does_not_offer_is_refused(
    client: TestClient, repository: MonitorRepository, params: dict[str, str]
) -> None:
    """An unknown state, an empty search and one too long answer 422 rather than the whole list."""
    _ = repository
    assert client.get("/v1/monitors", params=params, headers=A).status_code == 422
