"""Behavior of the monitor health and incident state machine, through `transition()`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from app.domains.incidents.models import (
    IncidentPolicy,
    MonitorHealth,
    MonitorState,
    NoOp,
    Observation,
    OpenIncident,
    Outcome,
    RequestConfirmation,
    ResolveIncident,
    TransitionResult,
)
from app.domains.incidents.state_machine import transition

ORG = "org1"
MONITOR = "mon1"
PRIMARY = "us-east-1"
CONFIRMER = "us-west-2"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def at(minute: int) -> datetime:
    """Return a timestamp `minute` minutes after T0.

    Args:
        minute: Minutes after T0.

    Returns:
        The timestamp.
    """
    return T0 + timedelta(minutes=minute)


def primary(outcome: Outcome, minute: int, *, in_maintenance: bool = False) -> Observation:
    """Build a primary-region observation.

    Args:
        outcome: The check outcome.
        minute: Minutes after T0.
        in_maintenance: Whether a maintenance window is active.

    Returns:
        The observation.
    """
    return Observation(
        monitor_id=MONITOR,
        outcome=outcome,
        region=PRIMARY,
        is_confirmation=False,
        observed_at=at(minute),
        in_maintenance=in_maintenance,
    )


def confirmation(outcome: Outcome, minute: int, *, in_maintenance: bool = False) -> Observation:
    """Build a second-region confirmation observation.

    Args:
        outcome: The check outcome.
        minute: Minutes after T0.
        in_maintenance: Whether a maintenance window is active.

    Returns:
        The observation.
    """
    return Observation(
        monitor_id=MONITOR,
        outcome=outcome,
        region=CONFIRMER,
        is_confirmation=True,
        observed_at=at(minute),
        in_maintenance=in_maintenance,
    )


def fresh() -> MonitorState:
    """Return a healthy monitor with no history.

    Returns:
        The initial state.
    """
    return MonitorState(org_id=ORG, monitor_id=MONITOR)


def run(observations: list[Observation], policy: IncidentPolicy | None = None) -> list[TransitionResult]:
    """Apply observations in order from a fresh state.

    Args:
        observations: The observations to apply.
        policy: The policy to use; the default policy when None.

    Returns:
        Each step's result.
    """
    active = policy or IncidentPolicy()
    state = fresh()
    results: list[TransitionResult] = []
    for observation in observations:
        result = transition(state, observation, active)
        results.append(result)
        state = result.state
    return results


def confirmed_outage(start: int = 0) -> list[Observation]:
    """Return a primary failure followed by a failed confirmation.

    Args:
        start: The minute of the primary failure.

    Returns:
        The two observations.
    """
    return [primary("down", start), confirmation("down", start)]


def only_noop(result: TransitionResult) -> str:
    """Assert the result holds exactly one NoOp and return its reason.

    Args:
        result: The transition result.

    Returns:
        The NoOp reason.
    """
    assert len(result.effects) == 1
    effect = result.effects[0]
    assert isinstance(effect, NoOp)
    return effect.reason


def test_steady_up_is_a_noop() -> None:
    """A passing check on a healthy monitor changes nothing downstream."""
    result = run([primary("up", 0)])[-1]
    assert result.state.health == "up"
    assert only_noop(result) == "steady"


def test_primary_failure_requests_confirmation() -> None:
    """Up to failing asks the second region to confirm."""
    result = run([primary("down", 0)])[-1]
    assert result.state.health == "failing"
    assert result.effects == (RequestConfirmation(monitor_id=MONITOR, failed_region=PRIMARY, observed_at=at(0)),)


def test_confirmation_is_requested_only_on_the_transition() -> None:
    """A second primary failure while failing does not request again."""
    result = run([primary("down", 0), primary("down", 1)])[-1]
    assert result.state.health == "failing"
    assert only_noop(result) == "awaiting_confirmation"


def test_confirmed_failure_marks_down_and_counts_one() -> None:
    """A failed confirmation confirms the outage and counts toward the threshold."""
    result = run(confirmed_outage())[-1]
    assert result.state.health == "down"
    assert result.state.confirmed_down == 1
    assert result.state.open_incident is None
    assert only_noop(result) == "below_threshold"


@pytest.mark.parametrize("outcome", ["up", "degraded"])
def test_confirmation_that_passes_resets_to_up(outcome: Outcome) -> None:
    """An unconfirmed failure goes back to up and never opens an incident."""
    result = run([primary("down", 0), confirmation(outcome, 0)])[-1]
    assert result.state.health == "up"
    assert result.state.confirmed_down == 0
    assert result.state.open_incident is None
    assert only_noop(result) == "confirmation_cleared"


def test_incident_opens_at_default_threshold_of_two() -> None:
    """The second confirmed failure opens an incident with the dedup key."""
    results = run([*confirmed_outage(), primary("down", 1)])
    result = results[-1]
    incident_id = f"{MONITOR}-20261209T120000000000Z"
    assert result.state.confirmed_down == 2
    assert result.effects == (
        OpenIncident(
            incident_id=incident_id,
            dedup_key=f"{ORG}:{MONITOR}:{incident_id}",
            severity="critical",
            summary=f"Monitor {MONITOR} is down from {PRIMARY}",
            started_at=at(0),
        ),
    )
    assert result.state.open_incident is not None
    assert result.state.open_incident.dedup_key == f"{ORG}:{MONITOR}:{incident_id}"


@pytest.mark.parametrize(("threshold", "opens_on_step"), [(1, 2), (2, 3), (3, 4)])
def test_threshold_is_configurable(threshold: int, opens_on_step: int) -> None:
    """The incident opens on the confirmed failure that reaches the threshold."""
    observations = [*confirmed_outage(), primary("down", 1), primary("down", 2)]
    results = run(observations, IncidentPolicy(threshold=threshold))
    opened = [index + 1 for index, result in enumerate(results) if isinstance(result.effects[0], OpenIncident)]
    assert opened == [opens_on_step]


def test_threshold_below_one_is_rejected() -> None:
    """A zero threshold is a configuration error."""
    with pytest.raises(ValueError, match="threshold"):
        IncidentPolicy(threshold=0)


def test_injected_incident_id_and_severity() -> None:
    """The incident id factory and severity come from the policy."""
    policy = IncidentPolicy(severity="error", incident_id_factory=lambda org, mon, _start: f"{org}-{mon}-fixed")
    result = run([*confirmed_outage(), primary("down", 1)], policy)[-1]
    effect = result.effects[0]
    assert isinstance(effect, OpenIncident)
    assert effect.incident_id == f"{ORG}-{MONITOR}-fixed"
    assert effect.dedup_key == f"{ORG}:{MONITOR}:{ORG}-{MONITOR}-fixed"
    assert effect.severity == "error"


def test_further_failures_do_not_reopen() -> None:
    """Failures after opening keep counting but emit no second open."""
    result = run([*confirmed_outage(), primary("down", 1), primary("down", 2)])[-1]
    assert result.state.confirmed_down == 3
    assert only_noop(result) == "incident_already_open"


def test_one_primary_success_resolves() -> None:
    """A single passing primary check resolves the incident with the same dedup key."""
    results = run([*confirmed_outage(), primary("down", 1), primary("up", 2)])
    opened = results[-2].effects[0]
    assert isinstance(opened, OpenIncident)
    result = results[-1]
    assert result.state.health == "up"
    assert result.state.open_incident is None
    assert result.state.confirmed_down == 0
    assert result.effects == (
        ResolveIncident(
            incident_id=opened.incident_id,
            dedup_key=opened.dedup_key,
            severity="critical",
            summary=f"Monitor {MONITOR} has recovered",
            started_at=at(0),
            resolved_at=at(2),
        ),
    )


def test_confirmer_success_does_not_resolve() -> None:
    """Only the primary region resolves; a stray confirmation while down is ignored."""
    results = run([*confirmed_outage(), primary("down", 1), confirmation("up", 2)])
    result = results[-1]
    assert result.state == results[-2].state
    assert only_noop(result) == "unsolicited_confirmation"


def test_recovery_before_threshold_emits_nothing() -> None:
    """A confirmed-down monitor that recovers under the threshold resets without an incident."""
    result = run([*confirmed_outage(), primary("up", 1)])[-1]
    assert result.state.health == "up"
    assert result.state.confirmed_down == 0
    assert only_noop(result) == "recovered_before_incident"


def test_degraded_is_tracked_but_never_opens() -> None:
    """Degraded checks set the flag and keep the monitor up."""
    results = run([primary("degraded", 0), primary("degraded", 1), primary("degraded", 2)])
    for result in results:
        assert result.state.health == "up"
        assert result.state.degraded is True
        assert result.state.open_incident is None
        assert isinstance(result.effects[0], NoOp)
    cleared = run([primary("degraded", 0), primary("up", 1)])[-1]
    assert cleared.state.degraded is False


def test_degraded_primary_check_resolves_an_incident() -> None:
    """A degraded check is reachable, so it ends an outage."""
    result = run([*confirmed_outage(), primary("down", 1), primary("degraded", 2)])[-1]
    assert isinstance(result.effects[0], ResolveIncident)
    assert result.state.degraded is True


def test_maintenance_suppresses_opening_but_records_state() -> None:
    """During maintenance failures are counted and confirmed, but nothing opens."""
    observations = [
        primary("down", 0, in_maintenance=True),
        confirmation("down", 0, in_maintenance=True),
        primary("down", 1, in_maintenance=True),
    ]
    results = run(observations)
    assert isinstance(results[0].effects[0], RequestConfirmation)
    result = results[-1]
    assert result.state.health == "down"
    assert result.state.confirmed_down == 2
    assert result.state.open_incident is None
    assert only_noop(result) == "maintenance"


def test_incident_opens_once_maintenance_ends() -> None:
    """The first failure after the window opens an incident dated from the outage start."""
    observations = [
        primary("down", 0, in_maintenance=True),
        confirmation("down", 0, in_maintenance=True),
        primary("down", 1, in_maintenance=True),
        primary("down", 2),
    ]
    effect = run(observations)[-1].effects[0]
    assert isinstance(effect, OpenIncident)
    assert effect.started_at == at(0)


def test_out_of_order_observation_is_ignored() -> None:
    """An observation older than the last one leaves state untouched."""
    results = run([primary("down", 5), primary("up", 4)])
    assert results[-1].state == results[-2].state
    assert only_noop(results[-1]) == "out_of_order"


@pytest.mark.parametrize(
    "observations",
    [
        [primary("down", 0), primary("down", 0)],
        [*confirmed_outage(), confirmation("down", 0)],
        [*confirmed_outage(), primary("down", 1), primary("down", 1)],
        [*confirmed_outage(), primary("down", 1), primary("up", 2), primary("up", 2)],
    ],
    ids=["request", "confirm", "open", "resolve"],
)
def test_duplicate_delivery_is_idempotent(observations: list[Observation]) -> None:
    """Redelivering the last observation changes nothing and emits no second action."""
    results = run(observations)
    assert results[-1].state == results[-2].state
    assert only_noop(results[-1]) == "duplicate"


def test_observation_for_another_monitor_is_rejected() -> None:
    """Applying a different monitor's observation is a caller bug."""
    other = primary("down", 0).model_copy(update={"monitor_id": "other"})
    with pytest.raises(ValueError, match="other"):
        transition(fresh(), other, IncidentPolicy())


@dataclass(frozen=True)
class Step:
    """One row of the lifecycle table.

    Attributes:
        observation: The observation applied.
        health: The expected health afterwards.
        confirmed_down: The expected confirmed failure count afterwards.
        effect: The expected effect type.
    """

    observation: Observation
    health: MonitorHealth
    confirmed_down: int
    effect: type[RequestConfirmation | OpenIncident | ResolveIncident | NoOp]


LIFECYCLE = [
    Step(primary("up", 0), "up", 0, NoOp),
    Step(primary("down", 1), "failing", 0, RequestConfirmation),
    Step(confirmation("down", 1), "down", 1, NoOp),
    Step(primary("down", 2), "down", 2, OpenIncident),
    Step(primary("down", 3), "down", 3, NoOp),
    Step(primary("up", 4), "up", 0, ResolveIncident),
    Step(primary("down", 5), "failing", 0, RequestConfirmation),
    Step(confirmation("up", 5), "up", 0, NoOp),
    Step(primary("down", 6), "failing", 0, RequestConfirmation),
    Step(confirmation("down", 6), "down", 1, NoOp),
    Step(primary("down", 7), "down", 2, OpenIncident),
    Step(primary("up", 8), "up", 0, ResolveIncident),
    Step(primary("up", 9), "up", 0, NoOp),
]


def test_lifecycle_through_flapping_to_resolve() -> None:
    """Walk up, failing, confirmed down, threshold, open, resolve, flap, reopen and resolve."""
    results = run([step.observation for step in LIFECYCLE])
    for index, (step, result) in enumerate(zip(LIFECYCLE, results, strict=True)):
        assert result.state.health == step.health, index
        assert result.state.confirmed_down == step.confirmed_down, index
        assert len(result.effects) == 1, index
        assert isinstance(result.effects[0], step.effect), index
    opens = [effect for result in results for effect in result.effects if isinstance(effect, OpenIncident)]
    resolves = [effect for result in results for effect in result.effects if isinstance(effect, ResolveIncident)]
    assert [effect.dedup_key for effect in resolves] == [effect.dedup_key for effect in opens]
    assert len({effect.dedup_key for effect in opens}) == 2
    assert [effect.started_at for effect in opens] == [at(1), at(6)]
