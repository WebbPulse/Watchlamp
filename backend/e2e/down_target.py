"""What the confirmer case reads back from the API, and how it waits for the next scheduled check.

The case (`e2e.test_confirmed_incident`) points a monitor at the stage's own switchable target
(`app.domains.e2e_target`) and follows it down and up. Everything here is free of a deployed
stage, so the unit suite covers it.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

CONFIRMER_REGION: Final = "us-east-1"
"""The region that must agree a monitor is down before an incident opens."""

CHECK_INTERVAL_S: Final = 180
"""The case's check interval, the shortest the Free plan allows."""

TRANSITION_TIMEOUT: Final = 2.0 * CHECK_INTERVAL_S
"""Seconds to wait for a flip to show: one full interval, and as long again for a late or slow run."""

POLL_INTERVAL: Final = 10.0
"""Seconds between reads while waiting."""

MONITOR_NAME_PREFIX: Final = "e2e confirmer "
"""What every monitor the case creates is named with, so a later run can find one left behind."""

LEFT_BEHIND_AFTER: Final = timedelta(hours=1)
"""How old one of the case's monitors is before it can only be a dead run's, well past a job's length."""


class TransitionNotSeenError(Exception):
    """A state the case waited for never arrived."""


class ListedMonitor(BaseModel):
    """The part of a listed monitor the case reads.

    Attributes:
        monitor_id: The monitor.
        name: Its name.
        created_at: When it was created.
    """

    monitor_id: str
    name: str
    created_at: datetime


class CheckEntry(BaseModel):
    """The part of one stored check result the case reads.

    Attributes:
        checked_at: When the check ran.
        region: Where it ran from.
        role: Whether it was the scheduled check or the confirmation.
        outcome: What it found.
    """

    checked_at: datetime
    region: str
    role: Literal["primary", "confirmation"]
    outcome: Literal["up", "down", "degraded"]


class OpenedIncident(BaseModel):
    """The part of an incident the case reads.

    Attributes:
        incident_id: The incident.
        monitor_id: The monitor it is about, None for one opened by hand.
        status: Its status, `resolved` once closed.
        created_at: When the check that opened it ran.
    """

    incident_id: str
    monitor_id: str | None = None
    status: str
    created_at: datetime


def left_behind(monitors: Iterable[ListedMonitor], now: datetime) -> tuple[str, ...]:
    """Name the monitors an earlier run of the case died without deleting.

    Args:
        monitors: The account's monitors.
        now: The current time.

    Returns:
        Their ids, never a run still in progress or a monitor the case did not create.
    """
    return tuple(
        monitor.monitor_id
        for monitor in monitors
        if monitor.name.startswith(MONITOR_NAME_PREFIX) and now - monitor.created_at > LEFT_BEHIND_AFTER
    )


def confirmation_failure(incident: OpenedIncident, results: Iterable[CheckEntry]) -> str | None:
    """Say why an incident does not count as opened by the second region's agreement.

    A confirmer that cannot answer is replaced by a re-run from the primary region, which also
    opens an incident, so the region is part of the proof.

    Args:
        incident: The incident.
        results: The monitor's stored results.

    Returns:
        What is wrong, or None when a down confirmation from the second region came no later
        than the incident.
    """
    confirmations = [entry for entry in results if entry.role == "confirmation" and entry.outcome == "down"]
    if not confirmations:
        return "The incident opened with no down confirmation stored"
    remote = [entry for entry in confirmations if entry.region == CONFIRMER_REGION]
    if not remote:
        regions = ", ".join(sorted({entry.region for entry in confirmations}))
        return f"The down confirmation ran from {regions}, not {CONFIRMER_REGION}, so the confirmer did not answer"
    if min(entry.checked_at for entry in remote) > incident.created_at:
        return f"The incident opened before {CONFIRMER_REGION} confirmed the failure"
    return None


def wait_until[T](  # noqa: PLR0913
    read: Callable[[], T | None],
    waiting_for: str,
    *,
    timeout: float = TRANSITION_TIMEOUT,
    interval: float = POLL_INTERVAL,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Read until something is there, at least once and never after the timeout.

    Args:
        read: Returns what is waited for, or None while it is not there.
        waiting_for: What that is, for the error.
        timeout: Seconds to wait.
        interval: Seconds between reads.
        clock: Returns monotonic seconds.
        sleep: Waits for a number of seconds.

    Returns:
        What `read` found.

    Raises:
        TransitionNotSeenError: When it was not there in time.
    """
    deadline = clock() + timeout
    while True:
        found = read()
        if found is not None:
            return found
        if clock() + interval > deadline:
            msg = f"Saw no {waiting_for} within {timeout:.0f}s"
            raise TransitionNotSeenError(msg)
        sleep(interval)
