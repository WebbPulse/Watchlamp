"""The canary: one real monitor of the API's own `/health`, owned by the system org.

It is created through the same service as `POST /v1/monitors` and checked by the same
schedule, shard and worker as a customer's monitor, so a missing canary result means
scheduled checks are not running. It has no alert sinks; CloudWatch watches its metric.

`CanaryProvisioner.ensure` runs on every deploy. It creates the canary once and afterwards
repairs whatever drifted: its definition, its shard membership and its shard's schedule.
Anything it cannot put right raises, which fails the deploy.

Each scheduled canary check writes one `CanaryUp` value, 1 when the check was up and 0 when
it was not, under a fixed dimension. Its sample count is how often the canary ran.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from webbpulse.dynamodb import now_iso
from webbpulse.metrics import emit, metrics_enabled_from_env

from app.crypto import master_key_source
from app.domains.checks.cost import NAMESPACE
from app.domains.checks.models import CheckConfig
from app.domains.monitors.models import MonitorCreate
from app.domains.monitors.repository import MonitorConflictError, MonitorRepository, monitor_repository
from app.domains.monitors.secrets import monitor_header_envelope
from app.domains.monitors.service import create_monitor
from app.domains.monitors.shards import ScheduledShardMembership, shard_membership
from app.system_org import SYSTEM_ORG_ID

if TYPE_CHECKING:
    from typing import TextIO

    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.checks.models import CheckResult
    from app.domains.monitors.models import Monitor
    from app.settings import Settings

logger = logging.getLogger(__name__)

CANARY_MONITOR_ID: Final = "canary-api-health"
CANARY_NAME: Final = "Canary: API health"
CANARY_METRIC: Final = "CanaryUp"
CANARY_DIMENSION: Final = "api-health"

CanaryStatus = Literal["created", "repaired", "unchanged"]


class CanaryError(Exception):
    """The canary could not be put in place, so scheduled checks are unproven."""


def canary_definition(api_url: str) -> MonitorCreate:
    """Return the monitor the canary must be.

    Args:
        api_url: The public API origin.

    Returns:
        A GET of the API's `/health` every 300 seconds, expecting a 200.

    Raises:
        CanaryError: When no HTTPS API origin is configured.
    """
    if not api_url.startswith("https://"):
        msg = "API_URL must be the public https API origin"
        raise CanaryError(msg)
    check = CheckConfig.model_validate({"url": f"{api_url.rstrip('/')}/health", "expected_status": [200]})
    return MonitorCreate(name=CANARY_NAME, check=check, interval_s=300)


def is_canary(org_id: str, monitor_id: str) -> bool:
    """Report whether a monitor is the canary.

    Args:
        org_id: The monitor's org.
        monitor_id: The monitor.

    Returns:
        True for the system org's canary only.
    """
    return org_id == SYSTEM_ORG_ID and monitor_id == CANARY_MONITOR_ID


@dataclass(frozen=True, slots=True)
class CanaryProvisioner:
    """Creates the canary and repairs it.

    Attributes:
        monitors: The monitor repository.
        envelope: The monitor header envelope, unused by a canary with no headers.
        shards: The scheduled shard membership.
        definition: The monitor the canary must be.
    """

    monitors: MonitorRepository
    envelope: SecretEnvelope
    shards: ScheduledShardMembership
    definition: MonitorCreate

    def ensure(self) -> CanaryStatus:
        """Make sure the canary exists, matches its definition and is scheduled.

        Returns:
            What had to be done.

        Raises:
            CanaryError: When the canary is still not in a shard afterwards.
        """
        created = self._create_if_missing()
        redefined = self._restore_definition(self._stored())
        rejoined = self.shards.repair_member(self._stored())
        shard_id = self._stored().shard_id
        if shard_id is None or not self.shards.repository.holds(shard_id, CANARY_MONITOR_ID):
            msg = "the canary did not join a shard"
            raise CanaryError(msg)
        rescheduled = self.shards.repair_schedule(shard_id)
        status: CanaryStatus = "unchanged"
        if created:
            status = "created"
        elif redefined or rejoined or rescheduled:
            status = "repaired"
        logger.info("canary %s in shard %s", status, shard_id)
        return status

    def _create_if_missing(self) -> bool:
        """Create the canary unless it is stored.

        Returns:
            True when this call created it.
        """
        if self.monitors.find(SYSTEM_ORG_ID, CANARY_MONITOR_ID) is not None:
            return False
        try:
            create_monitor(
                self.monitors,
                self.shards,
                self.envelope,
                org_id=SYSTEM_ORG_ID,
                body=self.definition,
                monitor_id=CANARY_MONITOR_ID,
            )
        except MonitorConflictError:
            return False
        return True

    def _stored(self) -> Monitor:
        """Read the canary.

        Returns:
            The stored canary.

        Raises:
            CanaryError: When it is not stored.
        """
        stored = self.monitors.find(SYSTEM_ORG_ID, CANARY_MONITOR_ID)
        if stored is None:
            msg = "the canary is not stored"
            raise CanaryError(msg)
        return stored.monitor

    def _restore_definition(self, monitor: Monitor) -> bool:
        """Overwrite a canary that no longer matches its definition.

        Args:
            monitor: The stored canary.

        Returns:
            True when it had drifted.
        """
        fields = set(MonitorCreate.model_fields)
        if monitor.model_dump(mode="json", include=fields) == self.definition.model_dump(mode="json"):
            return False
        restored = monitor.model_copy(
            update={
                **{name: getattr(self.definition, name) for name in fields},
                "state": "pending" if monitor.paused else monitor.state,
                "version": monitor.version + 1,
                "updated_at": now_iso(),
            }
        )
        self.monitors.replace(restored, {}, expected_version=monitor.version)
        return True


def canary_provisioner(settings: Settings) -> CanaryProvisioner:
    """Return the canary provisioner the settings configure.

    Args:
        settings: The settings naming the API origin, table, scheduler and worker.

    Returns:
        The provisioner.

    Raises:
        CanaryError: When no API origin or no scheduler is configured.
    """
    definition = canary_definition(settings.api_url)
    shards = shard_membership(settings)
    if not isinstance(shards, ScheduledShardMembership):
        msg = "no check scheduler is configured"
        raise CanaryError(msg)
    return CanaryProvisioner(
        monitors=monitor_repository(settings),
        envelope=monitor_header_envelope(master_key_source(settings)),
        shards=shards,
        definition=definition,
    )


@dataclass(frozen=True, slots=True)
class CanaryMeter:
    """Records each scheduled canary check.

    Attributes:
        environment: The deployment environment, a metric dimension.
        enabled: Whether metrics are written at all.
        stream: Where the EMF line goes; stdout when None.
    """

    environment: str
    enabled: bool
    stream: TextIO | None = None

    def record(self, result: CheckResult) -> str | None:
        """Write one canary check's metric.

        Args:
            result: The canary's check result.

        Returns:
            The EMF line written, or None when metrics are off.
        """
        return emit(
            namespace=NAMESPACE,
            metrics={CANARY_METRIC: (1 if result.outcome == "up" else 0, "Count")},
            dimensions={"Environment": self.environment, "Canary": CANARY_DIMENSION},
            enabled=self.enabled,
            stream=self.stream,
        )


def canary_meter(settings: Settings) -> CanaryMeter:
    """Return the canary meter for the given settings.

    Args:
        settings: The settings naming the environment.

    Returns:
        A meter that writes only in staging and production, never under test.
    """
    return CanaryMeter(environment=settings.environment, enabled=metrics_enabled_from_env(settings.environment))
