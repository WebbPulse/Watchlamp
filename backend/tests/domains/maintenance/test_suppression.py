"""Suppression inside and outside a maintenance window, alone and through the state machine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.domains.incidents.models import IncidentPolicy, MonitorState, NoOp, Observation, OpenIncident
from app.domains.incidents.state_machine import transition
from app.domains.maintenance.models import MaintenanceCreate, MaintenanceWindow
from app.domains.maintenance.suppression import active_windows, is_suppressed, stamp_maintenance

ORG = "org1"
MONITOR = "mon1"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def at(minute: int) -> datetime:
    """Return a timestamp `minute` minutes after T0.

    Args:
        minute: Minutes after T0.

    Returns:
        The timestamp.
    """
    return T0 + timedelta(minutes=minute)


def window(start: int, end: int, components: tuple[str, ...] = (MONITOR,)) -> MaintenanceWindow:
    """Build a window from `start` to `end` minutes after T0.

    Args:
        start: Minutes after T0 it opens.
        end: Minutes after T0 it closes.
        components: The monitors it covers.

    Returns:
        The window.
    """
    return MaintenanceWindow(
        maintenance_id=f"mnt-{start}-{end}",
        org_id=ORG,
        title="Database upgrade",
        description="",
        starts_at=at(start),
        ends_at=at(end),
        components=components,
        version=1,
        created_at=T0,
        updated_at=T0,
    )


@pytest.mark.parametrize(
    ("minute", "suppressed"),
    [(9, False), (10, True), (15, True), (19, True), (20, False), (30, False)],
)
def test_window_is_half_open(minute: int, *, suppressed: bool) -> None:
    """A window covers its start and not its end."""
    assert is_suppressed([window(10, 20)], MONITOR, at(minute)) is suppressed


def test_only_named_monitors_are_suppressed() -> None:
    """A window leaves monitors it does not name alone."""
    windows = [window(0, 60, components=("other",))]

    assert not is_suppressed(windows, MONITOR, at(5))
    assert is_suppressed(windows, "other", at(5))


def test_active_windows_filters_by_time() -> None:
    """Only windows open at the moment are active."""
    early, current, late = window(0, 5), window(5, 15), window(20, 30)

    assert active_windows([early, current, late], at(10)) == [current]


def test_phase_follows_the_clock() -> None:
    """A window is scheduled, then in progress, then completed."""
    scheduled = window(10, 20)

    assert [scheduled.phase(at(m)) for m in (5, 10, 25)] == ["scheduled", "in_progress", "completed"]


def _down(minute: int, *, confirmation: bool = False) -> Observation:
    """Build a failing observation.

    Args:
        minute: Minutes after T0.
        confirmation: Whether it is the confirmer's.

    Returns:
        The observation.
    """
    return Observation(
        monitor_id=MONITOR,
        outcome="down",
        region="us-west-2" if confirmation else "us-east-1",
        is_confirmation=confirmation,
        observed_at=at(minute),
    )


def _run(observations: list[Observation], windows: list[MaintenanceWindow]) -> list[object]:
    """Feed stamped observations through the state machine and collect every effect.

    Args:
        observations: The observations, in order.
        windows: The org's maintenance windows.

    Returns:
        Every effect produced, in order.
    """
    state = MonitorState(org_id=ORG, monitor_id=MONITOR)
    policy = IncidentPolicy(threshold=2)
    effects: list[object] = []
    for observation in observations:
        result = transition(state, stamp_maintenance(observation, windows), policy)
        state = result.state
        effects.extend(result.effects)
    return effects


def test_an_outage_inside_a_window_opens_no_incident() -> None:
    """Failures that reach the threshold inside a window are held back as `maintenance`."""
    effects = _run([_down(1), _down(1, confirmation=True), _down(2)], [window(0, 30)])

    assert not any(isinstance(effect, OpenIncident) for effect in effects)
    assert effects[-1] == NoOp(reason="maintenance")


def test_the_same_outage_outside_a_window_opens_an_incident() -> None:
    """With no covering window, the same observations open an incident."""
    effects = _run([_down(1), _down(1, confirmation=True), _down(2)], [window(30, 60)])

    assert isinstance(effects[-1], OpenIncident)


def test_an_outage_that_outlasts_the_window_opens_after_it_closes() -> None:
    """The first failure after the window closes opens the incident."""
    effects = _run([_down(1), _down(1, confirmation=True), _down(2), _down(10)], [window(0, 5)])

    assert effects[-2] == NoOp(reason="maintenance")
    assert isinstance(effects[-1], OpenIncident)


def test_a_window_must_end_after_it_starts_and_not_run_too_long() -> None:
    """Empty, inverted and over-long windows are refused, as is a naive time."""
    base = {"title": "t", "components": [MONITOR]}
    for starts, ends in ((at(10), at(10)), (at(10), at(5)), (at(0), at(0) + timedelta(days=15))):
        with pytest.raises(ValidationError):
            MaintenanceCreate.model_validate({**base, "starts_at": starts, "ends_at": ends})
    with pytest.raises(ValidationError):
        MaintenanceCreate.model_validate({**base, "starts_at": "2026-12-09T12:00:00", "ends_at": at(10)})
    with pytest.raises(ValidationError):
        MaintenanceCreate.model_validate({"title": "t", "components": [], "starts_at": at(0), "ends_at": at(5)})
