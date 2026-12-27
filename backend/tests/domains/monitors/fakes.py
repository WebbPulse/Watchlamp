"""Test doubles for the monitors domain: a stored-monitor factory and a recording scheduler."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.domains.checks.models import CheckConfig
from app.domains.monitors.models import Monitor
from app.domains.monitors.secrets import seal_headers
from app.domains.monitors.shards import ScheduleRepair

if TYPE_CHECKING:
    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.monitors.models import IntervalSeconds
    from app.domains.monitors.repository import MonitorRepository

STAMP = "2026-12-09T12:00:00Z"
AUTHORIZATION = "Bearer s3cret"


def store_monitor(  # noqa: PLR0913
    repository: MonitorRepository,
    envelope: SecretEnvelope,
    *,
    org_id: str,
    monitor_id: str,
    interval_s: IntervalSeconds = 60,
    threshold: int = 2,
    paused: bool = False,
) -> Monitor:
    """Store a monitor of `https://example.com/` carrying a sealed Authorization header.

    Args:
        repository: The monitor repository.
        envelope: The monitor header envelope.
        org_id: The owning org.
        monitor_id: The monitor id.
        interval_s: Its check interval.
        threshold: Its consecutive-failure threshold.
        paused: Whether it is paused.

    Returns:
        The stored monitor, with no shard yet.
    """
    headers = {"Authorization": AUTHORIZATION}
    check = CheckConfig.model_validate({"url": "https://example.com/", "headers": headers})
    monitor = Monitor(
        monitor_id=monitor_id,
        org_id=org_id,
        name="Homepage",
        type="http",
        check=check,
        interval_s=interval_s,
        threshold=threshold,
        state="paused" if paused else "pending",
        consecutive_failures=0,
        shard_id=None,
        paused=paused,
        version=1,
        created_at=STAMP,
        updated_at=STAMP,
    )
    sealed = seal_headers(envelope, headers, org_id=org_id, monitor_id=monitor_id, stored={})
    repository.create(monitor, sealed, max_monitors=1000)
    return monitor


@dataclass
class RecordingScheduler:
    """A shard scheduler that records which schedules exist.

    Attributes:
        live: The shards with a schedule.
        ensured: Every shard `ensure` was called for, in order.
        deleted: Every shard `delete` was called for, in order.
    """

    live: set[str] = field(default_factory=set)
    ensured: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)

    def ensure(self, shard_id: str) -> str:
        """Record the shard's schedule.

        Args:
            shard_id: The shard.

        Returns:
            A schedule ARN naming the shard.
        """
        self.ensured.append(shard_id)
        self.live.add(shard_id)
        return f"arn:aws:scheduler:us-west-2:123456789012:schedule/checks/{shard_id}"

    def repair(self, shard_id: str) -> ScheduleRepair:
        """Restore the shard's schedule if it is missing.

        Args:
            shard_id: The shard.

        Returns:
            The schedule and whether it was missing.
        """
        missing = shard_id not in self.live
        return ScheduleRepair(schedule_arn=self.ensure(shard_id), changed=missing)

    def delete(self, shard_id: str) -> None:
        """Forget the shard's schedule.

        Args:
            shard_id: The shard.
        """
        self.deleted.append(shard_id)
        self.live.discard(shard_id)
