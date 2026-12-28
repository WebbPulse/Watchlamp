"""Re-render and publish status pages from what is stored.

A change to one monitor, its state or an incident that names it, re-renders only the org's
pages that show that monitor; an incident that names no monitor affects the whole org and
re-renders all of its pages. The nightly pass re-renders every page in every org, so the
90 daily bars roll over to the new UTC day even where nothing changed.

Each render reads the page, the latest state of each monitor it shows, their daily
rollups, the org's open and recently resolved incidents with their updates, and the org's
maintenance windows, then hands the document to the publisher.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, Protocol

from app.domains.statuspages.render import RECENT_INCIDENT_DAYS, IncidentHistory, render_status_json

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from datetime import date
    from typing import Any

    from app.domains.incidents.listing import UpdatePosition
    from app.domains.incidents.records import Incident, IncidentUpdate
    from app.domains.incidents.repository import StoredMonitorState
    from app.domains.maintenance.models import MaintenanceWindow
    from app.domains.statuspages.models import StatusPage
    from app.domains.statuspages.publisher import StatusPublisher
    from app.domains.statuspages.render import ComponentSignal
    from app.domains.statuspages.repository import HostClaim
    from app.domains.statuspages.uptime import DailyRollup

logger = logging.getLogger(__name__)

READ_PAGE_SIZE: Final = 100


class PageSource(Protocol):
    """Where status pages are read from, as `StatusPageRepository` reads them."""

    def find(self, org_id: str, page_id: str) -> StatusPage | None:
        """Read one page.

        Args:
            org_id: The org.
            page_id: The page.

        Returns:
            The page, or None when it is gone.
        """
        ...

    def all_for(self, org_id: str) -> list[StatusPage]:
        """Read every one of an org's pages.

        Args:
            org_id: The org.

        Returns:
            The pages.
        """
        ...

    def directory(self) -> list[HostClaim]:
        """List every page in every org.

        Returns:
            Each page's org and id.
        """
        ...


class StateSource(Protocol):
    """Where monitor states are read from, as `IncidentRepository` reads them."""

    def monitor_state(self, org_id: str, monitor_id: str) -> StoredMonitorState:
        """Read a monitor's state.

        Args:
            org_id: The org.
            monitor_id: The monitor.

        Returns:
            The state and its version, version 0 when none is stored.
        """
        ...


class IncidentSource(Protocol):
    """Where incidents and their updates are read from, as `IncidentRepository` reads them."""

    def list_page(
        self, org_id: str, *, limit: int, start_key: dict[str, Any] | None
    ) -> tuple[list[Incident], dict[str, Any] | None]:
        """Read one page of the org's incidents.

        Args:
            org_id: The org.
            limit: The most incidents to return.
            start_key: Where the previous page stopped.

        Returns:
            The incidents and the key to resume after.
        """
        ...

    def updates_page(
        self, org_id: str, incident_id: str, *, limit: int, after: UpdatePosition | None
    ) -> tuple[list[IncidentUpdate], UpdatePosition | None]:
        """Read one page of an incident's updates.

        Args:
            org_id: The org.
            incident_id: The incident.
            limit: The most updates to return.
            after: The position the previous page ended at.

        Returns:
            The updates and the position to resume after.
        """
        ...


class RollupSource(Protocol):
    """Where daily rollups are read from, as `RollupRepository` reads them."""

    def history(self, org_id: str, monitor_id: str, today: date) -> list[DailyRollup]:
        """Read a monitor's rollups for the days a page shows.

        Args:
            org_id: The org.
            monitor_id: The monitor.
            today: The last day, in UTC.

        Returns:
            The days that have a rollup.
        """
        ...


class WindowSource(Protocol):
    """Where maintenance windows are read from, as `MaintenanceRepository` reads them."""

    def all_for(self, org_id: str) -> list[MaintenanceWindow]:
        """Read every one of the org's windows.

        Args:
            org_id: The org.

        Returns:
            The windows.
        """
        ...


def _utc_now() -> datetime:
    """Return the current time in UTC.

    Returns:
        The time.
    """
    return datetime.now(UTC)


def signal_of(stored: StoredMonitorState) -> ComponentSignal | None:
    """Return what a monitor's stored state shows on a page.

    A failure still awaiting confirmation shows as up: only a confirmed outage reads as down.

    Args:
        stored: The monitor's stored state.

    Returns:
        The signal, or None when no state was ever stored, which shows as unknown.
    """
    if stored.version == 0:
        return None
    if stored.state.health == "down":
        return "down"
    if stored.state.degraded:
        return "degraded"
    return "up"


def pages_showing(pages: Sequence[StatusPage], monitor_ids: Collection[str]) -> list[StatusPage]:
    """Choose which of an org's pages a change to some monitors re-renders.

    Args:
        pages: The org's pages.
        monitor_ids: The monitors that changed; empty for a change to the whole org.

    Returns:
        Every page when no monitor is named, otherwise the pages showing any of them.
    """
    if not monitor_ids:
        return list(pages)
    changed = frozenset(monitor_ids)
    return [page for page in pages if page.monitor_ids & changed]


@dataclass(slots=True)
class StatusPageRefresher:
    """Renders status pages from stored inputs and publishes them.

    Attributes:
        pages: The status pages.
        states: The monitors' incident states.
        incidents: The org's incidents and updates.
        rollups: The monitors' daily rollups.
        windows: The org's maintenance windows.
        publisher: Where each rendered document goes.
        clock: The current time.
    """

    pages: PageSource
    states: StateSource
    incidents: IncidentSource
    rollups: RollupSource
    windows: WindowSource
    publisher: StatusPublisher
    clock: Callable[[], datetime] = field(default=_utc_now)

    def refresh_monitors(self, org_id: str, monitor_ids: Collection[str]) -> list[str]:
        """Re-render the org's pages that show any of the given monitors.

        Args:
            org_id: The org.
            monitor_ids: The monitors that changed; empty for a change to the whole org.

        Returns:
            The ids of the pages published.
        """
        chosen = pages_showing(self.pages.all_for(org_id), monitor_ids)
        if not chosen:
            return []
        now = self.clock()
        incidents = self._incidents(org_id, now)
        windows = self.windows.all_for(org_id)
        for page in chosen:
            self._publish(page, incidents, windows, now)
        return [page.page_id for page in chosen]

    def refresh_all(self) -> list[str]:
        """Re-render every page in every org, one org's shared inputs read once.

        A page that fails to render is logged and skipped, so one bad page never holds the
        rest of the nightly roll-over back.

        Returns:
            The ids of the pages published.
        """
        by_org: dict[str, list[str]] = {}
        for claim in self.pages.directory():
            by_org.setdefault(claim.org_id, []).append(claim.page_id)
        now = self.clock()
        published: list[str] = []
        for org_id, page_ids in by_org.items():
            incidents = self._incidents(org_id, now)
            windows = self.windows.all_for(org_id)
            for page_id in page_ids:
                page = self.pages.find(org_id, page_id)
                if page is None:
                    continue
                try:
                    self._publish(page, incidents, windows, now)
                except Exception:
                    logger.exception("cannot re-render status page %s", page_id)
                    continue
                published.append(page_id)
        return published

    def _publish(
        self,
        page: StatusPage,
        incidents: Sequence[IncidentHistory],
        windows: Sequence[MaintenanceWindow],
        now: datetime,
    ) -> None:
        """Render one page and publish it.

        Args:
            page: The page.
            incidents: The org's current incidents.
            windows: The org's maintenance windows.
            now: The render time.
        """
        today = now.astimezone(UTC).date()
        signals: dict[str, ComponentSignal] = {}
        rollups: dict[str, Sequence[DailyRollup]] = {}
        for monitor_id in page.monitor_ids:
            signal = signal_of(self.states.monitor_state(page.org_id, monitor_id))
            if signal is not None:
                signals[monitor_id] = signal
            rollups[monitor_id] = self.rollups.history(page.org_id, monitor_id, today)
        document = render_status_json(
            page, signals=signals, rollups=rollups, incidents=incidents, maintenance=windows, now=now
        )
        self.publisher.publish(page.page_id, document)

    def _incidents(self, org_id: str, now: datetime) -> list[IncidentHistory]:
        """Read the org's open and recently resolved incidents with their updates.

        Updates are read only for incidents a page can show, so an org's long history costs
        one read per incident item and none per old update.

        Args:
            org_id: The org.
            now: The render time.

        Returns:
            The incidents a page may show.
        """
        cutoff = now - timedelta(days=RECENT_INCIDENT_DAYS)
        histories: list[IncidentHistory] = []
        start_key: dict[str, Any] | None = None
        while True:
            incidents, start_key = self.incidents.list_page(org_id, limit=READ_PAGE_SIZE, start_key=start_key)
            histories.extend(
                IncidentHistory(incident=incident, updates=self._updates(org_id, incident.incident_id))
                for incident in incidents
                if incident.resolved_at is None or incident.resolved_at >= cutoff
            )
            if start_key is None:
                return histories

    def _updates(self, org_id: str, incident_id: str) -> list[IncidentUpdate]:
        """Read every update posted on an incident.

        Args:
            org_id: The org.
            incident_id: The incident.

        Returns:
            The updates.
        """
        updates: list[IncidentUpdate] = []
        after: UpdatePosition | None = None
        while True:
            page, after = self.incidents.updates_page(org_id, incident_id, limit=READ_PAGE_SIZE, after=after)
            updates.extend(page)
            if after is None:
                return updates
