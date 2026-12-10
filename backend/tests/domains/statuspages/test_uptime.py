"""Uptime percentage math."""

from __future__ import annotations

from datetime import date

import pytest

from app.domains.statuspages.uptime import DailyRollup, history_days, total_uptime, uptime_percent


@pytest.mark.parametrize(
    ("checks", "failures", "expected"),
    [
        (1440, 0, 100.0),
        (1440, 1440, 0.0),
        (1440, 720, 50.0),
        (1000, 1, 99.9),
        (3, 1, 66.66),
        (1_000_000, 1, 99.99),
        (7, 0, 100.0),
    ],
)
def test_uptime_percent_floors_to_two_decimals(checks: int, failures: int, expected: float) -> None:
    """Uptime is floored, so any failure keeps it below 100."""
    assert uptime_percent(checks, failures) == expected


def test_no_checks_has_no_uptime() -> None:
    """A day with no checks has no percentage rather than a perfect one."""
    assert uptime_percent(0, 0) is None
    assert total_uptime([]) is None


@pytest.mark.parametrize(("checks", "failures"), [(-1, 0), (1, -1), (1, 2)])
def test_impossible_counts_are_refused(checks: int, failures: int) -> None:
    """Negative counts or more failures than checks are refused."""
    with pytest.raises(ValueError, match="invalid"):
        uptime_percent(checks, failures)
    with pytest.raises(ValueError, match="invalid"):
        DailyRollup(day=date(2026, 12, 9), checks=checks, failures=failures)


def test_total_uptime_weights_days_by_their_checks() -> None:
    """A busy bad day weighs more than a quiet good one."""
    rollups = [
        DailyRollup(day=date(2026, 12, 8), checks=100, failures=0),
        DailyRollup(day=date(2026, 12, 9), checks=300, failures=100),
        DailyRollup(day=date(2026, 12, 10), checks=0, failures=0),
    ]

    assert total_uptime(rollups) == 75.0


def test_history_days_end_today_oldest_first() -> None:
    """The history covers 90 days ending today, oldest first, across a year boundary."""
    days = history_days(date(2027, 1, 15))

    assert len(days) == 90
    assert days[-1] == date(2027, 1, 15)
    assert days[0] == date(2026, 10, 18)
    assert days == sorted(days)
