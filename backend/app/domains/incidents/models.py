"""The incident state machine's inputs, state, policy and effects."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

Outcome = Literal["up", "down", "degraded"]
MonitorHealth = Literal["up", "failing", "down"]
Severity = Literal["critical", "error", "warning", "info"]
NoOpReason = Literal[
    "steady",
    "out_of_order",
    "duplicate",
    "unsolicited_confirmation",
    "awaiting_confirmation",
    "confirmation_cleared",
    "recovered_before_incident",
    "below_threshold",
    "maintenance",
    "incident_already_open",
]
IncidentIdFactory = Callable[[str, str, datetime], str]


class _Frozen(BaseModel):
    """An immutable, strictly-shaped model."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Observation(_Frozen):
    """One check result for a monitor, from the primary region or the confirmer.

    Attributes:
        monitor_id: The monitor the result belongs to.
        outcome: Whether the check passed, failed or passed slowly.
        region: The AWS region the check ran from.
        is_confirmation: True for the second-region confirmer's result.
        observed_at: When the check ran, timezone-aware.
        in_maintenance: True while a maintenance window covers the monitor.
    """

    monitor_id: str
    outcome: Outcome
    region: str
    is_confirmation: bool
    observed_at: AwareDatetime
    in_maintenance: bool = False


class ObservationKey(_Frozen):
    """The identity of an observation, used to drop a redelivered duplicate.

    Attributes:
        observed_at: When the check ran.
        region: The region it ran from.
        is_confirmation: Whether it came from the confirmer.
    """

    observed_at: AwareDatetime
    region: str
    is_confirmation: bool


class OpenIncidentRecord(_Frozen):
    """The incident currently open for a monitor.

    Attributes:
        incident_id: The incident's id.
        dedup_key: `<org>:<monitor>:<incident_id>`, shared by every sink.
        severity: The severity it was opened with.
        started_at: When the monitor first failed in this outage.
    """

    incident_id: str
    dedup_key: str
    severity: Severity
    started_at: AwareDatetime


class MonitorState(_Frozen):
    """A monitor's health between observations.

    Attributes:
        org_id: The owning organization.
        monitor_id: The monitor.
        health: `up`, `failing` (awaiting confirmation) or `down` (confirmed).
        degraded: True when the latest passing check was degraded.
        confirmed_down: Consecutive confirmed failures in the current outage.
        failing_since: When the current outage's first failure was observed.
        open_incident: The incident open for this monitor, if any.
        last_observed_at: When the latest applied observation ran.
        last_observation: The identity of the latest applied observation.
    """

    org_id: str
    monitor_id: str
    health: MonitorHealth = "up"
    degraded: bool = False
    confirmed_down: Annotated[int, Field(ge=0)] = 0
    failing_since: AwareDatetime | None = None
    open_incident: OpenIncidentRecord | None = None
    last_observed_at: AwareDatetime | None = None
    last_observation: ObservationKey | None = None


def deterministic_incident_id(org_id: str, monitor_id: str, started_at: datetime) -> str:
    """Derive an incident id from its monitor and the outage start.

    Args:
        org_id: The owning organization. Unused; kept so the signature matches `IncidentIdFactory`.
        monitor_id: The monitor the incident is for.
        started_at: When the outage started.

    Returns:
        `<monitor_id>-<UTC start as YYYYMMDDTHHMMSSffffffZ>`, stable across retries.
    """
    del org_id
    return f"{monitor_id}-{started_at.astimezone(UTC).strftime('%Y%m%dT%H%M%S%fZ')}"


@dataclass(frozen=True, slots=True)
class IncidentPolicy:
    """Per-monitor knobs for opening incidents.

    Attributes:
        threshold: Consecutive confirmed failures before an incident opens.
        severity: The severity sinks receive for this monitor's incidents.
        incident_id_factory: Builds an incident id from org, monitor and outage start.
    """

    threshold: int = 2
    severity: Severity = "critical"
    incident_id_factory: IncidentIdFactory = field(default=deterministic_incident_id)

    def __post_init__(self) -> None:
        """Reject a threshold below one.

        Raises:
            ValueError: If `threshold` is less than 1.
        """
        if self.threshold < 1:
            msg = f"threshold must be at least 1, got {self.threshold}"
            raise ValueError(msg)


class RequestConfirmation(_Frozen):
    """Ask the second region to re-run the failing check.

    Attributes:
        kind: The effect discriminator.
        monitor_id: The monitor to confirm.
        failed_region: The region whose check failed.
        observed_at: When the failing check ran.
    """

    kind: Literal["request_confirmation"] = "request_confirmation"
    monitor_id: str
    failed_region: str
    observed_at: AwareDatetime


class OpenIncident(_Frozen):
    """Open an incident and trigger every sink.

    Attributes:
        kind: The effect discriminator.
        incident_id: The new incident's id.
        dedup_key: `<org>:<monitor>:<incident_id>`.
        severity: The severity to report.
        summary: A one-line human description.
        started_at: When the outage started.
        resolved_at: Always None for an opening.
    """

    kind: Literal["open_incident"] = "open_incident"
    incident_id: str
    dedup_key: str
    severity: Severity
    summary: str
    started_at: AwareDatetime
    resolved_at: None = None


class ResolveIncident(_Frozen):
    """Resolve the open incident and resolve it in every sink.

    Attributes:
        kind: The effect discriminator.
        incident_id: The incident being resolved.
        dedup_key: The same key the opening used.
        severity: The severity it was opened with.
        summary: A one-line human description.
        started_at: When the outage started.
        resolved_at: When the recovering check ran.
    """

    kind: Literal["resolve_incident"] = "resolve_incident"
    incident_id: str
    dedup_key: str
    severity: Severity
    summary: str
    started_at: AwareDatetime
    resolved_at: AwareDatetime


class NoOp(_Frozen):
    """Nothing to do downstream.

    Attributes:
        kind: The effect discriminator.
        reason: Why the observation produced no action.
    """

    kind: Literal["noop"] = "noop"
    reason: NoOpReason


Effect = Annotated[RequestConfirmation | OpenIncident | ResolveIncident | NoOp, Field(discriminator="kind")]


class TransitionResult(_Frozen):
    """The outcome of applying one observation.

    Attributes:
        state: The monitor's state after the observation.
        effects: What the caller must do; a single `NoOp` when nothing.
    """

    state: MonitorState
    effects: tuple[Effect, ...]
