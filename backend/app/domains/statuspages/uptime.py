"""Uptime percentages from daily check rollups.

A percentage is floored to two decimals, so a day with any failed check never reads as
100.00, and a day with no checks has no percentage at all rather than a perfect one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable

HISTORY_DAYS: Final = 90
"""How many daily bars a status page shows."""

_BASIS_POINTS: Final = 10_000


@dataclass(frozen=True, slots=True)
class DailyRollup:
    """One monitor's checks over one UTC day, outside maintenance.

    Attributes:
        day: The UTC day.
        checks: How many checks ran.
        failures: How many of them failed.
    """

    day: date
    checks: int
    failures: int

    def __post_init__(self) -> None:
        """Refuse counts that cannot describe a day.

        Raises:
            ValueError: When either count is negative or failures exceed checks.
        """
        if self.checks < 0 or self.failures < 0 or self.failures > self.checks:
            msg = f"invalid rollup counts: {self.failures} failures of {self.checks} checks"
            raise ValueError(msg)


def uptime_percent(checks: int, failures: int) -> float | None:
    """Return the share of checks that passed, as a percentage floored to two decimals.

    Args:
        checks: How many checks ran.
        failures: How many failed.

    Returns:
        The percentage, or None when no check ran.

    Raises:
        ValueError: When either count is negative or failures exceed checks.
    """
    if checks < 0 or failures < 0 or failures > checks:
        msg = f"invalid counts: {failures} failures of {checks} checks"
        raise ValueError(msg)
    if checks == 0:
        return None
    return ((checks - failures) * _BASIS_POINTS // checks) / 100


def total_uptime(rollups: Iterable[DailyRollup]) -> float | None:
    """Return the uptime across several days, weighting each day by its checks.

    Args:
        rollups: The days to combine.

    Returns:
        The percentage, or None when no check ran on any of them.
    """
    checks = 0
    failures = 0
    for rollup in rollups:
        checks += rollup.checks
        failures += rollup.failures
    return uptime_percent(checks, failures)


def history_days(today: date, days: int = HISTORY_DAYS) -> list[date]:
    """Return the days a history covers, oldest first, ending with today.

    Args:
        today: The last day, in UTC.
        days: How many days to cover.

    Returns:
        The days.
    """
    return [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
