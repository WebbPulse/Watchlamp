"""The pure monitor health and incident state machine."""

from __future__ import annotations

from app.domains.incidents.models import (
    Effect,
    IncidentPolicy,
    MonitorState,
    NoOp,
    NoOpReason,
    Observation,
    ObservationKey,
    OpenIncident,
    OpenIncidentRecord,
    RequestConfirmation,
    ResolveIncident,
    TransitionResult,
)


def transition(state: MonitorState, observation: Observation, policy: IncidentPolicy) -> TransitionResult:
    """Apply one observation to a monitor's state.

    Args:
        state: The monitor's current state.
        observation: The new check result.
        policy: The monitor's threshold, severity and incident id factory.

    Returns:
        The new state and the effects the caller must carry out.

    Raises:
        ValueError: If the observation is for a different monitor.
    """
    if observation.monitor_id != state.monitor_id:
        msg = f"observation for {observation.monitor_id} applied to {state.monitor_id}"
        raise ValueError(msg)
    key = ObservationKey(
        observed_at=observation.observed_at,
        region=observation.region,
        is_confirmation=observation.is_confirmation,
    )
    if state.last_observation == key:
        return _noop(state, "duplicate")
    if state.last_observed_at is not None and observation.observed_at < state.last_observed_at:
        return _noop(state, "out_of_order")
    if observation.is_confirmation:
        return _apply_confirmation(state, observation, key, policy)
    if observation.outcome == "down":
        return _apply_primary_failure(state, observation, key, policy)
    return _apply_primary_success(state, observation, key)


def _noop(state: MonitorState, reason: NoOpReason) -> TransitionResult:
    """Return the state unchanged with a single `NoOp`.

    Args:
        state: The state to return.
        reason: Why nothing happens.

    Returns:
        The unchanged state and one `NoOp`.
    """
    return TransitionResult(state=state, effects=(NoOp(reason=reason),))


def _recorded(state: MonitorState, observation: Observation, key: ObservationKey) -> MonitorState:
    """Stamp the state with the observation that was applied.

    Args:
        state: The state to stamp.
        observation: The applied observation.
        key: Its identity.

    Returns:
        The state with `last_observed_at` and `last_observation` updated.
    """
    return state.model_copy(update={"last_observed_at": observation.observed_at, "last_observation": key})


def _apply_confirmation(
    state: MonitorState,
    observation: Observation,
    key: ObservationKey,
    policy: IncidentPolicy,
) -> TransitionResult:
    """Apply the confirmer's result to a failing monitor.

    Args:
        state: The current state.
        observation: The confirmer's result.
        key: Its identity.
        policy: The monitor's policy.

    Returns:
        `down` with one confirmed failure when the confirmer also failed, otherwise `up`.
    """
    if state.health != "failing":
        return _noop(state, "unsolicited_confirmation")
    if observation.outcome != "down":
        cleared = state.model_copy(update={"health": "up", "confirmed_down": 0, "failing_since": None})
        return TransitionResult(
            state=_recorded(cleared, observation, key), effects=(NoOp(reason="confirmation_cleared"),)
        )
    confirmed = state.model_copy(update={"health": "down", "confirmed_down": 1})
    return _maybe_open(_recorded(confirmed, observation, key), observation, policy)


def _apply_primary_failure(
    state: MonitorState,
    observation: Observation,
    key: ObservationKey,
    policy: IncidentPolicy,
) -> TransitionResult:
    """Apply a failed primary-region check.

    Args:
        state: The current state.
        observation: The failed check.
        key: Its identity.
        policy: The monitor's policy.

    Returns:
        `failing` with a confirmation request from `up`; one more confirmed failure from `down`.
    """
    if state.health == "up":
        failing = state.model_copy(
            update={"health": "failing", "degraded": False, "failing_since": observation.observed_at},
        )
        request = RequestConfirmation(
            monitor_id=state.monitor_id,
            failed_region=observation.region,
            observed_at=observation.observed_at,
        )
        return TransitionResult(state=_recorded(failing, observation, key), effects=(request,))
    if state.health == "failing":
        return TransitionResult(
            state=_recorded(state, observation, key),
            effects=(NoOp(reason="awaiting_confirmation"),),
        )
    counted = state.model_copy(update={"confirmed_down": state.confirmed_down + 1})
    return _maybe_open(_recorded(counted, observation, key), observation, policy)


def _maybe_open(state: MonitorState, observation: Observation, policy: IncidentPolicy) -> TransitionResult:
    """Open an incident when a confirmed-down monitor reaches its threshold.

    Args:
        state: The confirmed-down state, already counted and stamped.
        observation: The observation that counted the failure.
        policy: The monitor's policy.

    Returns:
        The state with an open incident and an `OpenIncident`, or a `NoOp` saying why not.
    """
    if state.open_incident is not None:
        return TransitionResult(state=state, effects=(NoOp(reason="incident_already_open"),))
    if state.confirmed_down < policy.threshold:
        return TransitionResult(state=state, effects=(NoOp(reason="below_threshold"),))
    if observation.in_maintenance:
        return TransitionResult(state=state, effects=(NoOp(reason="maintenance"),))
    started_at = state.failing_since or observation.observed_at
    incident_id = policy.incident_id_factory(state.org_id, state.monitor_id, started_at)
    record = OpenIncidentRecord(
        incident_id=incident_id,
        dedup_key=f"{state.org_id}:{state.monitor_id}:{incident_id}",
        severity=policy.severity,
        started_at=started_at,
    )
    effect = OpenIncident(
        incident_id=record.incident_id,
        dedup_key=record.dedup_key,
        severity=policy.severity,
        summary=f"Monitor {state.monitor_id} is down from {observation.region}",
        started_at=started_at,
    )
    return TransitionResult(state=state.model_copy(update={"open_incident": record}), effects=(effect,))


def _apply_primary_success(state: MonitorState, observation: Observation, key: ObservationKey) -> TransitionResult:
    """Apply a passing or degraded primary-region check.

    Args:
        state: The current state.
        observation: The passing check.
        key: Its identity.

    Returns:
        `up`, with a `ResolveIncident` when an incident was open.
    """
    recovered = _recorded(
        state.model_copy(
            update={
                "health": "up",
                "degraded": observation.outcome == "degraded",
                "confirmed_down": 0,
                "failing_since": None,
                "open_incident": None,
            },
        ),
        observation,
        key,
    )
    incident = state.open_incident
    if incident is not None:
        return TransitionResult(state=recovered, effects=(_resolve(state, incident, observation),))
    reason: NoOpReason = "steady" if state.health == "up" else "recovered_before_incident"
    return TransitionResult(state=recovered, effects=(NoOp(reason=reason),))


def _resolve(state: MonitorState, incident: OpenIncidentRecord, observation: Observation) -> Effect:
    """Build the effect that resolves an open incident.

    Args:
        state: The state before recovery.
        incident: The open incident.
        observation: The recovering check.

    Returns:
        The `ResolveIncident` effect.
    """
    return ResolveIncident(
        incident_id=incident.incident_id,
        dedup_key=incident.dedup_key,
        severity=incident.severity,
        summary=f"Monitor {state.monitor_id} has recovered",
        started_at=incident.started_at,
        resolved_at=observation.observed_at,
    )
