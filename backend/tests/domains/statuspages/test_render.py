"""Rendering `status.json` from fixtures."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.domains.incidents.records import Incident, IncidentUpdate, UpdateStatus
from app.domains.maintenance.models import MaintenanceWindow
from app.domains.statuspages.models import PageComponent, StatusPage, Theme
from app.domains.statuspages.render import (
    ComponentSignal,
    IncidentHistory,
    bar_status,
    build_status_document,
    render_status_json,
)
from app.domains.statuspages.uptime import DailyRollup

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
TODAY = NOW.date()
ORG = "org-a"


def _page(*components: PageComponent) -> StatusPage:
    """Build a page showing the given components, by default an API and a website.

    Args:
        components: The components, or none for the defaults.

    Returns:
        The page.
    """
    shown = components or (
        PageComponent(monitor_id="mon-api", name="API", group="Core"),
        PageComponent(monitor_id="mon-web", name="Website"),
    )
    return StatusPage(
        page_id="page-1",
        org_id=ORG,
        slug="acme",
        title="Acme status",
        components=shown,
        theme=Theme(),
        custom_domain=None,
        version=1,
        created_at=NOW,
        updated_at=NOW,
    )


def _incident(  # noqa: PLR0913
    incident_id: str,
    *,
    components: tuple[str, ...] = (),
    monitor_id: str | None = None,
    started: timedelta = timedelta(hours=1),
    resolved: timedelta | None = None,
    status: UpdateStatus = "investigating",
) -> IncidentHistory:
    """Build an incident with two updates.

    Args:
        incident_id: The incident.
        components: The monitors it affects.
        monitor_id: The monitor a monitor-opened incident belongs to.
        started: How long before NOW it started.
        resolved: How long before NOW it was resolved, or None while open.
        status: Its latest status.

    Returns:
        The incident and its updates.
    """
    started_at = NOW - started
    resolved_at = NOW - resolved if resolved is not None else None
    incident = Incident(
        incident_id=incident_id,
        org_id=ORG,
        source="monitor" if monitor_id else "manual",
        monitor_id=monitor_id,
        dedup_key=f"{ORG}:{monitor_id or 'manual'}:{incident_id}",
        title=f"Incident {incident_id}",
        severity="error",
        status="resolved" if resolved is not None else status,
        components=components,
        started_at=started_at,
        resolved_at=resolved_at,
        version=1,
        created_at=started_at,
        updated_at=started_at,
    )
    updates = [
        IncidentUpdate(
            update_id=f"{incident_id}-1",
            incident_id=incident_id,
            org_id=ORG,
            status="investigating",
            body="Looking into **it**.",
            posted_at=started_at,
        ),
        IncidentUpdate(
            update_id=f"{incident_id}-2",
            incident_id=incident_id,
            org_id=ORG,
            status=incident.status,
            body="Latest &lt;b&gt;news&lt;/b&gt;.",
            posted_at=started_at + timedelta(minutes=5),
        ),
    ]
    return IncidentHistory(incident=incident, updates=updates)


def _window(
    maintenance_id: str,
    *,
    starts: timedelta,
    components: tuple[str, ...],
    description: str = "Upgrading the *database*.",
) -> MaintenanceWindow:
    """Build a two-hour maintenance window.

    Args:
        maintenance_id: The window.
        starts: How long after NOW it opens; negative for one already open.
        components: The monitors it covers.
        description: The Markdown as the tenant wrote it.

    Returns:
        The window.
    """
    return MaintenanceWindow(
        maintenance_id=maintenance_id,
        org_id=ORG,
        title=f"Window {maintenance_id}",
        description=description,
        starts_at=NOW + starts,
        ends_at=NOW + starts + timedelta(hours=2),
        components=components,
        version=1,
        created_at=NOW,
        updated_at=NOW,
    )


def _render(
    page: StatusPage | None = None,
    *,
    signals: dict[str, ComponentSignal] | None = None,
    rollups: dict[str, list[DailyRollup]] | None = None,
    incidents: list[IncidentHistory] | None = None,
    maintenance: list[MaintenanceWindow] | None = None,
) -> dict[str, Any]:
    """Render a page to JSON and parse it back.

    Args:
        page: The page, or None for the default.
        signals: The monitors' signals, all up by default.
        rollups: The monitors' rollups.
        incidents: The org's incidents.
        maintenance: The org's windows.

    Returns:
        The parsed document.
    """
    rendered: dict[str, Any] = json.loads(
        render_status_json(
            page or _page(),
            signals=signals if signals is not None else {"mon-api": "up", "mon-web": "up"},
            rollups=rollups or {},
            incidents=incidents or [],
            maintenance=maintenance or [],
            now=NOW,
        )
    )
    return rendered


def test_all_up_page() -> None:
    """A page whose monitors are all up is operational, with its components in page order."""
    document = _render()

    assert document["schema_version"] == 1
    assert document["status"] == "operational"
    assert document["page"] == {
        "title": "Acme status",
        "slug": "acme",
        "theme": {"mode": "auto", "accent_color": "#2563eb"},
    }
    assert [(c["id"], c["name"], c["group"], c["status"]) for c in document["components"]] == [
        ("mon-api", "API", "Core", "operational"),
        ("mon-web", "Website", None, "operational"),
    ]
    assert "org-a" not in json.dumps(document)
    assert document["incidents"] == {"open": [], "recent": []}
    assert document["maintenance"] == []


def test_component_states_and_overall_status() -> None:
    """Signals map to component states and the page shows the worst of them."""
    degraded = _render(signals={"mon-api": "degraded", "mon-web": "up"})
    down = _render(signals={"mon-api": "degraded", "mon-web": "down"})
    unknown = _render(signals={"mon-api": "up"})

    assert degraded["status"] == "degraded"
    assert [c["status"] for c in down["components"]] == ["degraded", "outage"]
    assert down["status"] == "outage"
    assert [c["status"] for c in unknown["components"]] == ["operational", "unknown"]
    assert unknown["status"] == "operational"


def test_ninety_daily_bars() -> None:
    """Every component carries 90 bars ending today, with no data where no rollup exists."""
    rollups = {
        "mon-api": [
            DailyRollup(day=TODAY, checks=1440, failures=0),
            DailyRollup(day=TODAY - timedelta(days=1), checks=1000, failures=5),
            DailyRollup(day=TODAY - timedelta(days=2), checks=1000, failures=100),
            DailyRollup(day=TODAY - timedelta(days=90), checks=1000, failures=1000),
        ]
    }

    document = _render(rollups=rollups)
    api, web = document["components"]

    assert len(api["bars"]) == 90
    assert api["bars"][0]["day"] == (TODAY - timedelta(days=89)).isoformat()
    assert api["bars"][-1] == {"day": TODAY.isoformat(), "uptime": 100.0, "status": "operational"}
    assert api["bars"][-2] == {"day": (TODAY - timedelta(days=1)).isoformat(), "uptime": 99.5, "status": "degraded"}
    assert api["bars"][-3]["status"] == "outage"
    assert api["bars"][0]["status"] == "no_data"
    assert api["uptime_90d"] == 96.94
    assert web["uptime_90d"] is None
    assert {bar["status"] for bar in web["bars"]} == {"no_data"}


def test_bar_status_thresholds() -> None:
    """Bars are operational at 100, degraded down to 99 and an outage below."""
    assert bar_status(None) == "no_data"
    assert bar_status(100.0) == "operational"
    assert bar_status(99.99) == "degraded"
    assert bar_status(99.0) == "degraded"
    assert bar_status(98.99) == "outage"


def test_open_and_recent_incidents() -> None:
    """Open incidents and those resolved in the last 14 days show, newest first, with updates newest first."""
    incidents = [
        _incident("old-open", components=("mon-api",), started=timedelta(hours=5)),
        _incident("new-open", monitor_id="mon-web", components=("mon-web",), status="identified"),
        _incident("recent", components=("mon-api",), started=timedelta(days=3), resolved=timedelta(days=2)),
        _incident("stale", components=("mon-api",), started=timedelta(days=30), resolved=timedelta(days=15)),
    ]

    document = _render(incidents=incidents)
    open_ids = [incident["id"] for incident in document["incidents"]["open"]]

    assert open_ids == ["new-open", "old-open"]
    assert [incident["id"] for incident in document["incidents"]["recent"]] == ["recent"]
    newest = document["incidents"]["open"][0]
    assert newest["status"] == "identified"
    assert newest["components"] == ["mon-web"]
    assert [update["body"] for update in newest["updates"]] == [
        "Latest &lt;b&gt;news&lt;/b&gt;.",
        "Looking into **it**.",
    ]
    assert document["status"] == "degraded"


def test_open_manual_incident_degrades_an_operational_page() -> None:
    """An org-wide manual incident shows on the page and lifts it to degraded."""
    document = _render(incidents=[_incident("org-wide")])

    assert document["incidents"]["open"][0]["components"] == []
    assert document["status"] == "degraded"


def test_incidents_off_the_page_are_hidden() -> None:
    """An incident touching only monitors the page does not show never reaches it."""
    hidden = _incident("elsewhere", monitor_id="mon-secret", components=("mon-secret",))
    mixed = _incident("mixed", components=("mon-secret", "mon-api"))

    document = _render(incidents=[hidden, mixed])

    assert [incident["id"] for incident in document["incidents"]["open"]] == ["mixed"]
    assert document["incidents"]["open"][0]["components"] == ["mon-api"]
    assert "mon-secret" not in json.dumps(document)


def test_maintenance_on_the_page() -> None:
    """In-progress and scheduled windows covering the page show soonest first; others do not."""
    windows = [
        _window("later", starts=timedelta(days=2), components=("mon-web",)),
        _window("now", starts=timedelta(hours=-1), components=("mon-api", "mon-secret")),
        _window("done", starts=timedelta(hours=-5), components=("mon-api",)),
        _window("elsewhere", starts=timedelta(hours=1), components=("mon-secret",)),
    ]

    document = _render(maintenance=windows)

    assert [(w["id"], w["phase"], w["components"]) for w in document["maintenance"]] == [
        ("now", "in_progress", ["mon-api"]),
        ("later", "scheduled", ["mon-web"]),
    ]
    assert [c["status"] for c in document["components"]] == ["maintenance", "operational"]
    assert document["status"] == "maintenance"


@pytest.mark.parametrize("starts", [timedelta(hours=1), timedelta(hours=-1)])
@pytest.mark.parametrize(
    ("written", "published"),
    [
        ("<script>alert(1)</script>", "&lt;script&gt;alert(1)&lt;/script&gt;"),
        ('<img src=x onerror="alert(1)">', "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"),
        ("[click](javascript:alert(1))", "[click](#))"),
        ("go <javascript:alert(1)> now", "go # now"),
        ("&lt;b&gt;", "&amp;lt;b&amp;gt;"),
        ("R&D *upgrade*", "R&amp;D *upgrade*"),
    ],
)
def test_a_stored_description_is_sanitized_once_when_published(starts: timedelta, written: str, published: str) -> None:
    """A description is stored as written, so the document escapes it, in every phase it is shown."""
    window = _window("w1", starts=starts, components=("mon-api",), description=written)

    first, second = _render(maintenance=[window]), _render(maintenance=[window])

    assert first["maintenance"][0]["description"] == published
    assert second["maintenance"][0]["description"] == published


def test_maintenance_outranks_a_down_signal() -> None:
    """A monitor under maintenance shows maintenance, not an outage."""
    document = _render(
        signals={"mon-api": "down", "mon-web": "up"},
        maintenance=[_window("now", starts=timedelta(hours=-1), components=("mon-api",))],
    )

    assert document["components"][0]["status"] == "maintenance"


def test_build_matches_render() -> None:
    """The bytes are the model's JSON, and generation time is the render time."""
    page = _page(PageComponent(monitor_id="mon-api", name="API"))
    document = build_status_document(page, signals={}, rollups={}, incidents=[], maintenance=[], now=NOW)

    assert document.generated_at == NOW
    assert document.components[0].bars[-1].day == date(2026, 12, 9)
    assert json.loads(document.model_dump_json()) == _render(page, signals={})
