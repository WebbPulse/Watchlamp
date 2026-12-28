"""Re-rendering status pages from stored inputs, against the mocked table."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from app.domains.incidents.models import MonitorState
from app.domains.incidents.records import Incident, IncidentUpdate
from app.domains.incidents.repository import IncidentRepository, StoredMonitorState
from app.domains.maintenance.repository import MaintenanceRepository
from app.domains.statuspages.models import PageComponent, StatusPage, Theme
from app.domains.statuspages.publisher import InMemoryStatusPublisher
from app.domains.statuspages.refresh import StatusPageRefresher, pages_showing, signal_of
from app.domains.statuspages.repository import StatusPageRepository
from app.domains.statuspages.rollups import RollupRepository
from app.settings import get_settings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table
    from webbpulse.dynamodb import Page

ORG = "org-a"
OTHER_ORG = "org-b"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, now: datetime) -> None:
        """Start the clock.

        Args:
            now: The first time it reads.
        """
        self.now = now

    def __call__(self) -> datetime:
        """Read the clock.

        Returns:
            The current time.
        """
        return self.now


def page(page_id: str, *monitor_ids: str, org_id: str = ORG) -> StatusPage:
    """Build a page showing the given monitors.

    Args:
        page_id: The page, also its slug.
        monitor_ids: The monitors it shows.
        org_id: The owning org.

    Returns:
        The page.
    """
    return StatusPage(
        page_id=page_id,
        org_id=org_id,
        slug=page_id,
        title=f"{page_id} status",
        components=tuple(PageComponent(monitor_id=monitor_id, name=monitor_id) for monitor_id in monitor_ids),
        theme=Theme(),
        custom_domain=None,
        version=1,
        created_at=NOW,
        updated_at=NOW,
    )


def incident(incident_id: str, *, components: tuple[str, ...], resolved_at: datetime | None) -> Incident:
    """Build an incident on the given components.

    Args:
        incident_id: The incident.
        components: The monitors it affects.
        resolved_at: When it was resolved, None while open.

    Returns:
        The incident.
    """
    return Incident(
        incident_id=incident_id,
        org_id=ORG,
        source="manual",
        monitor_id=None,
        dedup_key=f"{ORG}:manual:{incident_id}",
        title=f"Incident {incident_id}",
        severity="error",
        status="resolved" if resolved_at is not None else "investigating",
        components=components,
        started_at=NOW - timedelta(days=30),
        resolved_at=resolved_at,
        version=1,
        created_at=NOW - timedelta(days=30),
        updated_at=NOW - timedelta(days=30),
    )


def first_update(of: Incident) -> IncidentUpdate:
    """Build the update an incident was declared with.

    Args:
        of: The incident.

    Returns:
        The update.
    """
    return IncidentUpdate(
        update_id=f"{of.incident_id}-u1",
        incident_id=of.incident_id,
        org_id=ORG,
        status=of.status,
        body="Looking into it.",
        posted_at=of.started_at,
    )


@pytest.fixture
def repositories(table: Table) -> dict[str, Any]:
    """Return every repository the refresher reads, over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repositories by role.
    """
    _ = table
    settings = get_settings()
    options = {"prefix": settings.dynamodb_table_prefix, "endpoint_url": settings.dynamodb_endpoint_url}
    return {
        "pages": StatusPageRepository(**options),
        "incidents": IncidentRepository(**options),
        "rollups": RollupRepository(**options),
        "windows": MaintenanceRepository(**options),
    }


@pytest.fixture
def clock() -> Clock:
    """Return a clock at the test's noon.

    Returns:
        The clock.
    """
    return Clock(NOW)


@pytest.fixture
def publisher() -> InMemoryStatusPublisher:
    """Return a publisher that keeps what it is given.

    Returns:
        The publisher.
    """
    return InMemoryStatusPublisher()


@pytest.fixture
def refresher(repositories: dict[str, Any], publisher: InMemoryStatusPublisher, clock: Clock) -> StatusPageRefresher:
    """Return a refresher over the mocked table.

    Args:
        repositories: The repositories by role.
        publisher: The recording publisher.
        clock: The test clock.

    Returns:
        The refresher.
    """
    return StatusPageRefresher(
        pages=repositories["pages"],
        states=repositories["incidents"],
        incidents=repositories["incidents"],
        rollups=repositories["rollups"],
        windows=repositories["windows"],
        publisher=publisher,
        clock=clock,
    )


def published(publisher: InMemoryStatusPublisher, page_id: str) -> dict[str, Any]:
    """Return a page's latest published document.

    Args:
        publisher: The recording publisher.
        page_id: The page.

    Returns:
        The parsed document.
    """
    document = publisher.latest(page_id)
    assert document is not None
    parsed: dict[str, Any] = json.loads(document)
    return parsed


def test_only_pages_showing_a_changed_monitor_are_chosen() -> None:
    """A monitor change picks the pages that show it; an org-wide change picks every page."""
    api = page("api", "mon-api")
    web = page("web", "mon-web")
    both = page("both", "mon-api", "mon-web")

    assert pages_showing([api, web, both], {"mon-api"}) == [api, both]
    assert pages_showing([api, web, both], {"mon-db"}) == []
    assert pages_showing([api, web, both], set()) == [api, web, both]


def test_a_state_shows_down_only_once_confirmed() -> None:
    """No state is unknown, a failure awaiting confirmation is up, and a confirmed outage is down."""
    state = MonitorState(org_id=ORG, monitor_id="mon-1")

    assert signal_of(StoredMonitorState(state=state, version=0)) is None
    assert signal_of(StoredMonitorState(state=state.model_copy(update={"health": "failing"}), version=1)) == "up"
    assert signal_of(StoredMonitorState(state=state.model_copy(update={"degraded": True}), version=1)) == "degraded"
    assert signal_of(StoredMonitorState(state=state.model_copy(update={"health": "down"}), version=1)) == "down"


def test_a_monitor_change_renders_its_pages_from_stored_state_and_rollups(
    refresher: StatusPageRefresher, repositories: dict[str, Any], publisher: InMemoryStatusPublisher
) -> None:
    """The pages showing the monitor are published with its state and today's uptime; others are not."""
    repositories["pages"].create(page("api", "mon-api"))
    repositories["pages"].create(page("web", "mon-web"))
    repositories["pages"].create(page("theirs", "mon-api", org_id=OTHER_ORG))
    down = MonitorState(org_id=ORG, monitor_id="mon-api", health="down")
    repositories["incidents"].commit([repositories["incidents"].state_action(down, expected_version=0)])
    repositories["rollups"].record(ORG, "mon-api", NOW, failed=False)
    repositories["rollups"].record(ORG, "mon-api", NOW, failed=True)

    assert refresher.refresh_monitors(ORG, {"mon-api"}) == ["api"]

    [component] = published(publisher, "api")["components"]
    assert component["status"] == "outage"
    assert component["bars"][-1] == {"day": NOW.date().isoformat(), "uptime": 50.0, "status": "outage"}
    assert publisher.latest("web") is None
    assert publisher.latest("theirs") is None


def test_open_and_recent_incidents_are_read_with_their_updates(
    refresher: StatusPageRefresher, repositories: dict[str, Any], publisher: InMemoryStatusPublisher
) -> None:
    """An old open incident and a recent resolution show; one resolved long ago does not."""
    repositories["pages"].create(page("api", "mon-api"))
    for item in (
        incident("i-open", components=("mon-api",), resolved_at=None),
        incident("i-recent", components=("mon-api",), resolved_at=NOW - timedelta(days=1)),
        incident("i-old", components=("mon-api",), resolved_at=NOW - timedelta(days=20)),
    ):
        repositories["incidents"].create(item, first_update(item))

    refresher.refresh_monitors(ORG, set())

    incidents = published(publisher, "api")["incidents"]
    assert [item["id"] for item in incidents["open"]] == ["i-open"]
    assert [item["id"] for item in incidents["recent"]] == ["i-recent"]
    assert incidents["open"][0]["updates"][0]["body"] == "Looking into it."


def test_the_page_is_the_same_once_older_incidents_are_filled_in(
    refresher: StatusPageRefresher, repositories: dict[str, Any], publisher: InMemoryStatusPublisher
) -> None:
    """A long incident resolved after the cutoff shows, whichever way the incidents are read."""
    repositories["pages"].create(page("api", "mon-api"))
    for item in (
        incident("i-open", components=("mon-api",), resolved_at=None),
        incident("i-long", components=("mon-api",), resolved_at=NOW - timedelta(days=14)),
        incident("i-old", components=("mon-api",), resolved_at=NOW - timedelta(days=14, seconds=1)),
    ):
        repositories["incidents"].create(item, first_update(item))

    refresher.refresh_monitors(ORG, set())
    before = published(publisher, "api")["incidents"]
    repositories["incidents"].fill_list_entries(ORG)
    refresher.refresh_monitors(ORG, set())
    after = published(publisher, "api")["incidents"]

    assert [item["id"] for item in after["open"]] == ["i-open"]
    assert [item["id"] for item in after["recent"]] == ["i-long"]
    assert after == before


def test_a_refresh_reads_no_more_incidents_as_history_grows(
    refresher: StatusPageRefresher, repositories: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Incidents resolved before the cutoff add nothing to what a refresh reads."""
    incidents: IncidentRepository = repositories["incidents"]
    query = incidents.query
    items_read: list[int] = []

    def counted(*args: Any, **kwargs: Any) -> Page:
        """Run a query and note how many items it read.

        Args:
            args: As the repository takes them.
            kwargs: As the repository takes them.

        Returns:
            The page.
        """
        result = query(*args, **kwargs)
        items_read.append(result.scanned_count)
        return result

    repositories["pages"].create(page("api", "mon-api"))
    shown = incident("i-open", components=("mon-api",), resolved_at=None)
    incidents.create(shown, first_update(shown))
    incidents.fill_list_entries(ORG)
    monkeypatch.setattr(incidents, "query", counted)

    refresher.refresh_monitors(ORG, set())
    before = sum(items_read)
    items_read.clear()
    for number in range(20):
        old = incident(f"i-old-{number}", components=("mon-api",), resolved_at=NOW - timedelta(days=20))
        incidents.create(old, first_update(old))
    refresher.refresh_monitors(ORG, set())

    assert before > 0
    assert sum(items_read) == before


def test_the_nightly_pass_rolls_every_page_over_to_the_new_day(
    refresher: StatusPageRefresher, repositories: dict[str, Any], publisher: InMemoryStatusPublisher, clock: Clock
) -> None:
    """After midnight every page in every org gains a bar for the new day and drops the oldest."""
    repositories["pages"].create(page("api", "mon-api"))
    repositories["pages"].create(page("theirs", "mon-x", org_id=OTHER_ORG))
    repositories["rollups"].record(ORG, "mon-api", NOW, failed=False)

    assert sorted(refresher.refresh_all()) == ["api", "theirs"]
    before = published(publisher, "api")["components"][0]["bars"]

    clock.now = NOW + timedelta(hours=12, minutes=5)
    assert sorted(refresher.refresh_all()) == ["api", "theirs"]
    after = published(publisher, "api")["components"][0]["bars"]

    assert len(after) == len(before)
    assert after[0]["day"] == before[1]["day"]
    assert after[-2] == before[-1]
    assert after[-1] == {"day": (NOW.date() + timedelta(days=1)).isoformat(), "uptime": None, "status": "no_data"}


def test_a_removed_page_leaves_the_nightly_pass(refresher: StatusPageRefresher, repositories: dict[str, Any]) -> None:
    """Deleting a page drops it from the directory the nightly pass reads."""
    kept = page("kept", "mon-api")
    gone = page("gone", "mon-api")
    repositories["pages"].create(kept)
    repositories["pages"].create(gone)

    repositories["pages"].remove(gone)

    assert refresher.refresh_all() == ["kept"]
