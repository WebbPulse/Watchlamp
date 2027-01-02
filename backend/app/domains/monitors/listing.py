"""The monitor list in triage order: problems first, then by name.

The check engine keeps each monitor's health on its own item, `MST#<monitor>`, versioned and
written in the transaction that opens or resolves its incident. The list reads that record
rather than a copy of it, so the order can never disagree with the incidents: every page
reads the org's monitors and their health, both strongly consistent, sorts them and cuts the
page out. A plan caps an org at a few hundred monitors, which keeps that to a few reads.

A filter drops monitors before the page is cut, so a filtered list keeps the same order and its
total is the exact number of monitors that match.

A cursor holds the position of the last monitor returned, not an offset, so a monitor that is
added, deleted or changes state between two pages never shifts the others: each one that kept
its position is returned exactly once. A monitor that goes down after the first page was read
moves ahead of the cursor, so it shows when the first page is read again.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Final, NamedTuple

from webbpulse.dynamodb import InvalidStartKey

if TYPE_CHECKING:
    from collections.abc import Mapping

    from webbpulse.listing import ListTotal

    from app.domains.incidents.models import MonitorState
    from app.domains.incidents.repository import IncidentRepository
    from app.domains.monitors.models import Monitor, MonitorStatus
    from app.domains.monitors.repository import MonitorRepository

STATE_RANKS: Final[Mapping[MonitorStatus, int]] = {"down": 0, "degraded": 1, "up": 2, "pending": 3, "paused": 3}
"""Where each state sorts: down, degraded, up, then everything not being watched yet or now."""
CURSOR_RANKS: Final[Mapping[str, int]] = {str(rank): rank for rank in STATE_RANKS.values()}
"""Each rank by the text a cursor holds it as."""


class MonitorPosition(NamedTuple):
    """Where a monitor stands in the list, which is also what a page cursor carries.

    Attributes:
        rank: Its state's rank.
        name: Its name as written; positions compare it without case.
        monitor_id: The monitor, which breaks ties between equal names.
    """

    rank: int
    name: str
    monitor_id: str

    @classmethod
    def of(cls, monitor: Monitor) -> MonitorPosition:
        """Return a monitor's position.

        Args:
            monitor: The monitor, carrying its current state.

        Returns:
            The position.
        """
        return cls(rank=STATE_RANKS[monitor.state], name=monitor.name, monitor_id=monitor.monitor_id)

    @classmethod
    def from_key(cls, key: Mapping[str, object]) -> MonitorPosition:
        """Read a position back from a decoded cursor.

        Args:
            key: The decoded cursor.

        Returns:
            The position.

        Raises:
            InvalidStartKey: When the cursor does not hold a position.
        """
        rank, name, monitor_id = CURSOR_RANKS.get(str(key.get("rank"))), key.get("name"), key.get("monitor_id")
        if rank is None or not isinstance(name, str) or not isinstance(monitor_id, str):
            raise InvalidStartKey
        return cls(rank=rank, name=name, monitor_id=monitor_id)

    def to_key(self) -> dict[str, str]:
        """Return the position as the key a cursor encodes.

        Returns:
            Each field by name.
        """
        return {"rank": str(self.rank), "name": self.name, "monitor_id": self.monitor_id}

    def sort_key(self) -> tuple[int, str, str]:
        """Return what positions are compared by.

        Returns:
            The rank, the name without case, and the monitor id.
        """
        return self.rank, self.name.casefold(), self.monitor_id


@dataclass(frozen=True, slots=True)
class MonitorFilter:
    """Which of an org's monitors to list.

    Attributes:
        states: Only monitors in one of these states, or empty for every state.
        text: Only monitors whose name or URL contains this, without case, or None for every one.
    """

    states: frozenset[MonitorStatus] = frozenset()
    text: str | None = None

    def scope(self) -> str:
        """Return what a cursor is bound to, so it only resumes the same filter.

        Returns:
            A digest of the states and the text, so the longest search still fits a cursor,
            or an empty string when nothing is filtered.
        """
        if not self.states and self.text is None:
            return ""
        canonical = json.dumps([sorted(self.states), (self.text or "").casefold()])
        return sha256(canonical.encode()).hexdigest()

    def matches_text(self, monitor: Monitor) -> bool:
        """Report whether a monitor's name or URL contains the text.

        Args:
            monitor: The monitor.

        Returns:
            True when it does, or when no text is asked for.
        """
        if self.text is None:
            return True
        wanted = self.text.casefold()
        return wanted in monitor.name.casefold() or wanted in str(monitor.check.url).casefold()

    def matches_state(self, monitor: Monitor) -> bool:
        """Report whether a monitor is in one of the states.

        Args:
            monitor: The monitor, carrying its current state.

        Returns:
            True when it is, or when no state is asked for.
        """
        return not self.states or monitor.state in self.states


class ListedMonitors(NamedTuple):
    """One page of the list.

    Attributes:
        monitors: The page's monitors, each carrying its current state.
        resume_after: The position to resume after, or None when there are no more.
        matching: How many monitors match the filter across every page.
    """

    monitors: list[Monitor]
    resume_after: MonitorPosition | None
    matching: int


def current_status(monitor: Monitor, health: MonitorState | None) -> MonitorStatus:
    """Work out a monitor's state from what the check engine recorded about it.

    A failure still awaiting confirmation reads as up, as it does on a status page: only a
    confirmed outage is down. The engine stores no health for a monitor that has only ever
    passed, so one with a recorded check and no health is up. A resumed monitor shows its last
    known health until its next check.

    Args:
        monitor: The monitor as stored.
        health: The health the engine stored for it, or None when it stored none.

    Returns:
        The state.
    """
    if monitor.paused:
        return "paused"
    if health is not None and health.health == "down":
        return "down"
    if health is not None and health.degraded:
        return "degraded"
    if health is None and monitor.last_checked_at is None:
        return "pending"
    return "up"


class MonitorListing:
    """Reads monitors with their current state, and lists them problems first."""

    def __init__(self, monitors: MonitorRepository, incidents: IncidentRepository) -> None:
        """Read from the given repositories.

        Args:
            monitors: Where the monitors are stored.
            incidents: Where the check engine stores each monitor's health.
        """
        self._monitors = monitors
        self._incidents = incidents

    def with_status(self, monitor: Monitor) -> Monitor:
        """Return a monitor carrying its current state.

        Args:
            monitor: The monitor as stored.

        Returns:
            The monitor with its state set from its recorded health.
        """
        stored = self._incidents.monitor_state(monitor.org_id, monitor.monitor_id)
        health = stored.state if stored.version > 0 else None
        return monitor.model_copy(update={"state": current_status(monitor, health)})

    def total(self, org_id: str) -> ListTotal:
        """Count the org's monitors exactly.

        Args:
            org_id: The org.

        Returns:
            The exact count.
        """
        return self._monitors.total(org_id)

    def page(self, org_id: str, *, limit: int, after: MonitorPosition | None, only: MonitorFilter) -> ListedMonitors:
        """Read one page of the org's monitors: down, degraded, up, then the rest, each by name.

        The text is matched before any health is read, so a search reads health only for the
        monitors it found.

        Args:
            org_id: The org.
            limit: The most monitors to return.
            after: The position the previous page ended at, or None for the first page.
            only: Which monitors to list.

        Returns:
            The page, the position to resume after and how many monitors match.
        """
        monitors = [monitor for monitor in self._monitors.all_for(org_id) if only.matches_text(monitor)]
        health = self._incidents.monitor_states(org_id, [monitor.monitor_id for monitor in monitors])
        current = [
            monitor.model_copy(update={"state": current_status(monitor, health.get(monitor.monitor_id))})
            for monitor in monitors
        ]
        matching = [monitor for monitor in current if only.matches_state(monitor)]
        ordered = sorted(matching, key=lambda monitor: MonitorPosition.of(monitor).sort_key())
        if after is not None:
            resume = after.sort_key()
            ordered = [monitor for monitor in ordered if MonitorPosition.of(monitor).sort_key() > resume]
        page = ordered[:limit]
        return ListedMonitors(
            monitors=page,
            resume_after=MonitorPosition.of(page[-1]) if len(ordered) > limit else None,
            matching=len(matching),
        )
