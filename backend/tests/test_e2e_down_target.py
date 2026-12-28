"""The confirmer case's verdicts: what counts as confirmed, what is left behind, and how it waits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Final, Literal

import pytest

from app.domains.monitors.plans import PLAN_LIMITS
from e2e.down_target import (
    CHECK_INTERVAL_S,
    CONFIRMER_REGION,
    LEFT_BEHIND_AFTER,
    MONITOR_NAME_PREFIX,
    CheckEntry,
    ListedMonitor,
    OpenedIncident,
    TransitionNotSeenError,
    confirmation_failure,
    left_behind,
    wait_until,
)
from tests.test_e2e_inbound_mail import FakeTime

NOW: Final = datetime(2026, 12, 27, 12, tzinfo=UTC)
INCIDENT: Final = OpenedIncident(incident_id="i-1", monitor_id="m-1", status="investigating", created_at=NOW)


def _entry(
    *,
    region: str = CONFIRMER_REGION,
    role: Literal["primary", "confirmation"] = "confirmation",
    outcome: Literal["up", "down", "degraded"] = "down",
    checked_at: datetime = NOW,
) -> CheckEntry:
    """Build a stored result, a down confirmation from the confirmer's region by default.

    Args:
        region: Where it ran from.
        role: Scheduled check or confirmation.
        outcome: What it found.
        checked_at: When it ran.

    Returns:
        The result.
    """
    return CheckEntry(checked_at=checked_at, region=region, role=role, outcome=outcome)


def test_an_incident_the_second_region_confirmed_passes() -> None:
    primary = _entry(region="us-west-2", role="primary", checked_at=NOW - timedelta(seconds=1))

    assert confirmation_failure(INCIDENT, [_entry(), primary]) is None


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        (_entry(role="primary"), "no down confirmation"),
        (_entry(outcome="up"), "no down confirmation"),
        (_entry(region="us-west-2"), "ran from us-west-2"),
        (_entry(checked_at=NOW + timedelta(seconds=1)), "opened before us-east-1"),
    ],
)
def test_an_incident_opened_any_other_way_fails(entry: CheckEntry, expected: str) -> None:
    failure = confirmation_failure(INCIDENT, [entry])

    assert failure is not None
    assert expected in failure


def test_only_the_cases_own_old_monitors_are_left_behind() -> None:
    old = NOW - LEFT_BEHIND_AFTER - timedelta(seconds=1)
    monitors = [
        ListedMonitor(monitor_id="dead-run", name=f"{MONITOR_NAME_PREFIX}1", created_at=old),
        ListedMonitor(monitor_id="live-run", name=f"{MONITOR_NAME_PREFIX}2", created_at=NOW),
        ListedMonitor(monitor_id="fixture", name="Isolation fixture", created_at=old),
    ]

    assert left_behind(monitors, NOW) == ("dead-run",)


def test_the_wait_returns_what_it_reads_as_soon_as_it_is_there() -> None:
    time = FakeTime()
    reads = iter([None, None, "opened"])

    found = wait_until(lambda: next(reads), "incident", timeout=60, interval=10, clock=time.clock, sleep=time.sleep)

    assert found == "opened"
    assert time.slept == [10, 10]


def test_the_wait_gives_up_inside_its_timeout() -> None:
    time = FakeTime()

    with pytest.raises(TransitionNotSeenError, match="Saw no incident within 25s"):
        wait_until(lambda: None, "incident", timeout=25, interval=10, clock=time.clock, sleep=time.sleep)

    assert time.now <= 25


def test_the_interval_is_the_free_plans_shortest() -> None:
    assert PLAN_LIMITS["free"].min_interval_s == CHECK_INTERVAL_S
