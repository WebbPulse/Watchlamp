"""A monitor's daily uptime and response times as the API serves them."""

from collections.abc import Iterable
from datetime import date
from typing import Self

from pydantic import BaseModel, ConfigDict

from app.domains.checks.response_times import ResponseTimeHistogram
from app.domains.statuspages.rollups import DailyPerformance
from app.domains.statuspages.uptime import DailyRollup, history_days, uptime_percent


class DailyUptime(BaseModel):
    """One UTC day of a monitor's scheduled checks, outside maintenance.

    Attributes:
        day: The UTC day.
        partial: True for today, whose checks are still running.
        checks: How many checks ran.
        failures: How many of them failed.
        uptime: The percentage that passed, floored to two decimals, None when none ran.
        response_samples: How many checks got a response and so a response time.
        response_p50_ms: The estimated median response time, None without samples.
        response_p95_ms: The estimated 95th percentile response time, None without samples.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    day: date
    partial: bool
    checks: int
    failures: int
    uptime: float | None
    response_samples: int
    response_p50_ms: float | None
    response_p95_ms: float | None

    @classmethod
    def from_rollup(cls, rollup: DailyRollup, response_times: ResponseTimeHistogram, *, partial: bool) -> Self:
        """Build the served day from its stored counters.

        Args:
            rollup: The day's check counts.
            response_times: The day's response times.
            partial: True when the day is not over.

        Returns:
            The day.
        """
        return cls(
            day=rollup.day,
            partial=partial,
            checks=rollup.checks,
            failures=rollup.failures,
            uptime=uptime_percent(rollup.checks, rollup.failures),
            response_samples=response_times.samples,
            response_p50_ms=response_times.percentile(50),
            response_p95_ms=response_times.percentile(95),
        )


class MonitorUptime(BaseModel):
    """A monitor's uptime and response times, one entry per UTC day.

    Attributes:
        days: Every day asked for, oldest first, ending with today.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    days: tuple[DailyUptime, ...]

    @classmethod
    def from_history(cls, history: Iterable[DailyPerformance], *, today: date, days: int) -> Self:
        """Build the full window from the days that have a rollup.

        Args:
            history: The stored days, in any order.
            today: The last day, in UTC.
            days: How many days the window covers.

        Returns:
            The window, with a day that has no rollup present and empty.
        """
        stored = {entry.rollup.day: entry for entry in history}
        served: list[DailyUptime] = []
        for day in history_days(today, days):
            entry = stored.get(day)
            rollup = entry.rollup if entry is not None else DailyRollup(day=day, checks=0, failures=0)
            response_times = entry.response_times if entry is not None else ResponseTimeHistogram()
            served.append(DailyUptime.from_rollup(rollup, response_times, partial=day == today))
        return cls(days=tuple(served))
