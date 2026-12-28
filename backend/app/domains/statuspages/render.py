"""Render a status page's `status.json` from its inputs, with no I/O.

The document carries everything the static page shows: each component's current status,
its 90 daily bars and 90-day uptime, the open and recently resolved incidents that touch
the page, and the maintenance that is scheduled or under way. Nothing about a monitor the
page does not show reaches the document, and no org id is written to it.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict

from app.domains.incidents.records import Incident, IncidentUpdate, UpdateStatus
from app.domains.incidents.sanitize import sanitize_markdown
from app.domains.maintenance.models import MaintenancePhase, MaintenanceWindow
from app.domains.statuspages.models import StatusPage, Theme
from app.domains.statuspages.uptime import HISTORY_DAYS, DailyRollup, history_days, total_uptime, uptime_percent

ComponentSignal = Literal["up", "degraded", "down"]
ComponentStatus = Literal["operational", "degraded", "outage", "maintenance", "unknown"]
BarStatus = Literal["operational", "degraded", "outage", "no_data"]

SCHEMA_VERSION: Final = 1
RECENT_INCIDENT_DAYS: Final = 14
MAX_RECENT_INCIDENTS: Final = 20
DEGRADED_BAR_FLOOR: Final = 99.0
"""A day at or above this uptime, but short of 100, shows as degraded rather than an outage."""

_SIGNAL_STATUS: Final[Mapping[ComponentSignal, ComponentStatus]] = {
    "up": "operational",
    "degraded": "degraded",
    "down": "outage",
}
_SEVERITY: Final[Mapping[ComponentStatus, int]] = {
    "unknown": 0,
    "operational": 1,
    "maintenance": 2,
    "degraded": 3,
    "outage": 4,
}


@dataclass(frozen=True, slots=True)
class IncidentHistory:
    """An incident and the updates posted on it.

    Attributes:
        incident: The incident.
        updates: Its updates, in any order.
    """

    incident: Incident
    updates: Sequence[IncidentUpdate]


class _Document(BaseModel):
    """A frozen part of the published document."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class DailyBar(_Document):
    """One day of a component's history.

    Attributes:
        day: The UTC day.
        uptime: The day's uptime percentage, or None without data.
        status: How the bar is coloured.
    """

    day: date
    uptime: float | None
    status: BarStatus


class ComponentDocument(_Document):
    """One component as the page shows it.

    Attributes:
        id: The monitor the component shows.
        name: Its public name.
        group: The group it is listed under, or None.
        status: Its current status.
        uptime_90d: Its uptime over the history, or None without data.
        bars: Its daily bars, oldest first.
    """

    id: str
    name: str
    group: str | None
    status: ComponentStatus
    uptime_90d: float | None
    bars: tuple[DailyBar, ...]


class UpdateDocument(_Document):
    """One posted incident update.

    Attributes:
        status: The incident's status as of this update.
        body: Sanitized Markdown.
        posted_at: When it was posted.
    """

    status: UpdateStatus
    body: str
    posted_at: AwareDatetime


class IncidentDocument(_Document):
    """One incident as the page shows it.

    Attributes:
        id: The incident.
        title: Its public headline.
        status: Its latest status.
        started_at: When it started.
        resolved_at: When it was resolved, or None while open.
        components: The page's components it affects; empty when it affects the whole org.
        updates: Its updates, newest first.
    """

    id: str
    title: str
    status: UpdateStatus
    started_at: AwareDatetime
    resolved_at: AwareDatetime | None
    components: tuple[str, ...]
    updates: tuple[UpdateDocument, ...]


class IncidentsDocument(_Document):
    """The incidents a page shows.

    Attributes:
        open: Unresolved incidents, newest first.
        recent: Incidents resolved in the last `RECENT_INCIDENT_DAYS` days, newest first.
    """

    open: tuple[IncidentDocument, ...]
    recent: tuple[IncidentDocument, ...]


class MaintenanceDocument(_Document):
    """One maintenance window as the page shows it.

    Attributes:
        id: The window.
        title: Its public headline.
        description: Markdown, sanitized as the document is rendered.
        starts_at: When it opens.
        ends_at: When it closes.
        phase: Scheduled or in progress.
        components: The page's components it covers.
    """

    id: str
    title: str
    description: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    phase: MaintenancePhase
    components: tuple[str, ...]


class PageDocument(_Document):
    """What the page is.

    Attributes:
        title: The public headline.
        slug: Its label under the shared status domain.
        theme: How it looks.
    """

    title: str
    slug: str
    theme: Theme


class StatusDocument(_Document):
    """The whole `status.json`.

    Attributes:
        schema_version: The document's shape version.
        generated_at: When it was rendered.
        page: What the page is.
        status: The page's overall status, the worst of its components.
        components: Its components, in page order.
        incidents: Its open and recent incidents.
        maintenance: Its scheduled and in-progress maintenance, soonest first.
    """

    schema_version: int
    generated_at: AwareDatetime
    page: PageDocument
    status: ComponentStatus
    components: tuple[ComponentDocument, ...]
    incidents: IncidentsDocument
    maintenance: tuple[MaintenanceDocument, ...]


def bar_status(uptime: float | None) -> BarStatus:
    """Colour a day by its uptime.

    Args:
        uptime: The day's uptime percentage, or None without data.

    Returns:
        `no_data`, `operational` at 100, `degraded` down to `DEGRADED_BAR_FLOOR`, else `outage`.
    """
    if uptime is None:
        return "no_data"
    if uptime >= 100:  # noqa: PLR2004
        return "operational"
    return "degraded" if uptime >= DEGRADED_BAR_FLOOR else "outage"


def _bars(rollups: Iterable[DailyRollup], today: date) -> tuple[tuple[DailyBar, ...], float | None]:
    """Build a component's daily bars and its uptime over the same days.

    Args:
        rollups: The component's rollups, any days, any order.
        today: The last day shown.

    Returns:
        The bars, oldest first, and the uptime across them.
    """
    days = history_days(today, HISTORY_DAYS)
    shown = set(days)
    by_day = {rollup.day: rollup for rollup in rollups if rollup.day in shown}
    bars: list[DailyBar] = []
    for day in days:
        rollup = by_day.get(day)
        uptime = uptime_percent(rollup.checks, rollup.failures) if rollup is not None else None
        bars.append(DailyBar(day=day, uptime=uptime, status=bar_status(uptime)))
    return tuple(bars), total_uptime(by_day.values())


def _component_status(
    monitor_id: str, signals: Mapping[str, ComponentSignal], maintenance: Sequence[MaintenanceWindow], now: datetime
) -> ComponentStatus:
    """Return a component's current status, maintenance taking precedence.

    Args:
        monitor_id: The component's monitor.
        signals: The latest signal of each monitor.
        maintenance: The org's maintenance windows.
        now: The render time.

    Returns:
        The status.
    """
    if any(window.covers(monitor_id, now) for window in maintenance):
        return "maintenance"
    signal = signals.get(monitor_id)
    return _SIGNAL_STATUS[signal] if signal is not None else "unknown"


def _incident(history: IncidentHistory, page_monitors: frozenset[str]) -> IncidentDocument | None:
    """Render an incident for a page, or None when it touches none of the page's components.

    An incident naming no components and no monitor affects the whole org and shows on
    every page.

    Args:
        history: The incident and its updates.
        page_monitors: The monitors the page shows.

    Returns:
        The rendered incident, or None.
    """
    incident = history.incident
    affected = set(incident.components)
    if incident.monitor_id is not None:
        affected.add(incident.monitor_id)
    shown = affected & page_monitors
    if affected and not shown:
        return None
    updates = sorted(history.updates, key=lambda update: (update.posted_at, update.update_id), reverse=True)
    return IncidentDocument(
        id=incident.incident_id,
        title=incident.title,
        status=incident.status,
        started_at=incident.started_at,
        resolved_at=incident.resolved_at,
        components=tuple(component for component in incident.components if component in shown) or tuple(sorted(shown)),
        updates=tuple(
            UpdateDocument(status=update.status, body=update.body, posted_at=update.posted_at) for update in updates
        ),
    )


def _incidents(incidents: Iterable[IncidentHistory], page_monitors: frozenset[str], now: datetime) -> IncidentsDocument:
    """Split the page's incidents into open and recently resolved.

    Args:
        incidents: The org's incidents.
        page_monitors: The monitors the page shows.
        now: The render time.

    Returns:
        The open and recent incidents, newest first.
    """
    cutoff = now - timedelta(days=RECENT_INCIDENT_DAYS)
    open_: list[IncidentDocument] = []
    recent: list[IncidentDocument] = []
    for history in incidents:
        rendered = _incident(history, page_monitors)
        if rendered is None:
            continue
        if rendered.resolved_at is None:
            open_.append(rendered)
        elif rendered.resolved_at >= cutoff:
            recent.append(rendered)
    open_.sort(key=lambda item: item.started_at, reverse=True)
    recent.sort(key=lambda item: item.resolved_at or item.started_at, reverse=True)
    return IncidentsDocument(open=tuple(open_), recent=tuple(recent[:MAX_RECENT_INCIDENTS]))


def _maintenance(
    windows: Iterable[MaintenanceWindow], page_monitors: frozenset[str], now: datetime
) -> tuple[MaintenanceDocument, ...]:
    """Render the scheduled and in-progress windows that cover the page.

    Descriptions are stored as the tenant wrote them, so this is where they are sanitized
    for the public page.

    Args:
        windows: The org's maintenance windows.
        page_monitors: The monitors the page shows.
        now: The render time.

    Returns:
        The windows, soonest first.
    """
    shown: list[MaintenanceDocument] = []
    for window in windows:
        phase = window.phase(now)
        components = tuple(component for component in window.components if component in page_monitors)
        if phase == "completed" or not components:
            continue
        shown.append(
            MaintenanceDocument(
                id=window.maintenance_id,
                title=window.title,
                description=sanitize_markdown(window.description),
                starts_at=window.starts_at,
                ends_at=window.ends_at,
                phase=phase,
                components=components,
            )
        )
    shown.sort(key=lambda item: (item.starts_at, item.id))
    return tuple(shown)


def _overall(components: Iterable[ComponentDocument], *, has_open_incident: bool) -> ComponentStatus:
    """Return the page's overall status, the worst of its components.

    An open incident lifts an otherwise operational page to degraded.

    Args:
        components: The rendered components.
        has_open_incident: Whether an incident touching the page is open.

    Returns:
        The overall status, `operational` for a page with nothing known.
    """
    worst: ComponentStatus = "operational"
    for component in components:
        if _SEVERITY[component.status] > _SEVERITY[worst]:
            worst = component.status
    if has_open_incident and _SEVERITY[worst] < _SEVERITY["degraded"]:
        return "degraded"
    return worst


def build_status_document(  # noqa: PLR0913
    page: StatusPage,
    *,
    signals: Mapping[str, ComponentSignal],
    rollups: Mapping[str, Sequence[DailyRollup]],
    incidents: Sequence[IncidentHistory],
    maintenance: Sequence[MaintenanceWindow],
    now: datetime,
) -> StatusDocument:
    """Build a page's status document from its inputs.

    Args:
        page: The status page.
        signals: The latest signal of each monitor; a missing monitor shows as unknown.
        rollups: Each monitor's daily rollups.
        incidents: The org's incidents with their updates.
        maintenance: The org's maintenance windows.
        now: The render time, timezone-aware.

    Returns:
        The document.
    """
    page_monitors = page.monitor_ids
    today = now.astimezone(UTC).date()
    components: list[ComponentDocument] = []
    for component in page.components:
        bars, uptime = _bars(rollups.get(component.monitor_id, ()), today)
        components.append(
            ComponentDocument(
                id=component.monitor_id,
                name=component.name,
                group=component.group,
                status=_component_status(component.monitor_id, signals, maintenance, now),
                uptime_90d=uptime,
                bars=bars,
            )
        )
    rendered_incidents = _incidents(incidents, page_monitors, now)
    return StatusDocument(
        schema_version=SCHEMA_VERSION,
        generated_at=now,
        page=PageDocument(title=page.title, slug=page.slug, theme=page.theme),
        status=_overall(components, has_open_incident=bool(rendered_incidents.open)),
        components=tuple(components),
        incidents=rendered_incidents,
        maintenance=_maintenance(maintenance, page_monitors, now),
    )


def render_status_json(  # noqa: PLR0913
    page: StatusPage,
    *,
    signals: Mapping[str, ComponentSignal],
    rollups: Mapping[str, Sequence[DailyRollup]],
    incidents: Sequence[IncidentHistory],
    maintenance: Sequence[MaintenanceWindow],
    now: datetime,
) -> bytes:
    """Render a page's `status.json`.

    Args:
        page: The status page.
        signals: The latest signal of each monitor; a missing monitor shows as unknown.
        rollups: Each monitor's daily rollups.
        incidents: The org's incidents with their updates.
        maintenance: The org's maintenance windows.
        now: The render time, timezone-aware.

    Returns:
        The document as UTF-8 JSON.
    """
    document = build_status_document(
        page, signals=signals, rollups=rollups, incidents=incidents, maintenance=maintenance, now=now
    )
    return document.model_dump_json().encode()
