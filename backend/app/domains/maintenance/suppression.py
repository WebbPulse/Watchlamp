"""Suppression: whether a maintenance window covers a monitor at a moment.

The incident engine and the alert dispatcher evaluate this against the org's windows at the
time of each observation or effect, so nothing is stored on the monitor and a window that
is moved or deleted takes effect on the next check.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from app.domains.incidents.models import Observation
    from app.domains.maintenance.models import MaintenanceWindow


def active_windows(windows: Iterable[MaintenanceWindow], at: datetime) -> list[MaintenanceWindow]:
    """Return the windows open at a moment.

    Args:
        windows: The org's windows.
        at: The moment, timezone-aware.

    Returns:
        The open windows, in the order given.
    """
    return [window for window in windows if window.is_active(at)]


def is_suppressed(windows: Iterable[MaintenanceWindow], monitor_id: str, at: datetime) -> bool:
    """Report whether any window suppresses a monitor at a moment.

    Args:
        windows: The org's windows.
        monitor_id: The monitor.
        at: The moment, timezone-aware.

    Returns:
        True when an open window names the monitor.
    """
    return any(window.covers(monitor_id, at) for window in windows)


def stamp_maintenance(observation: Observation, windows: Iterable[MaintenanceWindow]) -> Observation:
    """Mark an observation as under maintenance when a window covers it.

    The state machine keeps counting failures under maintenance but opens no incident, so
    an outage that outlasts the window opens one on the first check after it closes.

    Args:
        observation: The check result.
        windows: The org's windows.

    Returns:
        The observation with `in_maintenance` set from the windows.
    """
    suppressed = is_suppressed(windows, observation.monitor_id, observation.observed_at)
    return observation.model_copy(update={"in_maintenance": suppressed})
