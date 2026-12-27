"""Monitor creation, shared by the API route and the canary."""

from __future__ import annotations

from typing import TYPE_CHECKING

from webbpulse.dynamodb import new_ulid, now_iso

from app.domains.monitors.models import Monitor, MonitorCreate
from app.domains.monitors.plans import PLAN_LIMITS, PlanLimitExceededError, check_interval
from app.domains.monitors.repository import MonitorQuotaExceededError, MonitorRepository
from app.domains.monitors.secrets import seal_headers

if TYPE_CHECKING:
    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.monitors.shards import ShardMembership


def create_monitor(  # noqa: PLR0913
    repository: MonitorRepository,
    shards: ShardMembership,
    envelope: SecretEnvelope,
    *,
    org_id: str,
    body: MonitorCreate,
    monitor_id: str | None = None,
) -> Monitor:
    """Create a monitor in an org, within its plan's quota and interval, and schedule it.

    Args:
        repository: The monitor repository.
        shards: The shard membership to join an active monitor to.
        envelope: The envelope sealing its header values.
        org_id: The owning org.
        body: The monitor to create.
        monitor_id: The id to create it under, or None to mint one.

    Returns:
        The created monitor, with its header values redacted.

    Raises:
        PlanLimitExceededError: When the plan's quota or minimum interval refuses it.
        MonitorConflictError: When a monitor with that id already exists.
        MissingHeaderValueError: When a header carries the redaction marker.
        MasterKeyUnavailable: When header values cannot be sealed.
    """
    plan = repository.plan(org_id)
    check_interval(plan, body.interval_s)
    monitor_id = monitor_id or new_ulid()
    sealed = seal_headers(envelope, body.check.headers, org_id=org_id, monitor_id=monitor_id, stored={})
    created_at = now_iso()
    monitor = Monitor(
        monitor_id=monitor_id,
        org_id=org_id,
        name=body.name,
        type=body.type,
        check=body.check,
        interval_s=body.interval_s,
        threshold=body.threshold,
        state="paused" if body.paused else "pending",
        consecutive_failures=0,
        shard_id=None,
        paused=body.paused,
        version=1,
        created_at=created_at,
        updated_at=created_at,
    )
    limit = PLAN_LIMITS[plan].max_monitors
    try:
        repository.create(monitor, sealed, max_monitors=limit)
    except MonitorQuotaExceededError as error:
        msg = f"The {plan} plan allows {limit} monitors."
        raise PlanLimitExceededError(msg) from error
    if not monitor.paused:
        shards.join(monitor)
    return monitor.redacted()
