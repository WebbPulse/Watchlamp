"""The plan entitlement table and its interval gate."""

from __future__ import annotations

import pytest

from app.domains.monitors.plans import (
    PLAN_LIMITS,
    Plan,
    PlanLimitExceededError,
    allows_custom_domain,
    check_custom_domain,
    check_interval,
    parse_plan,
)


def test_limits_follow_the_pricing_decision() -> None:
    """Free 10 at 3 min, Starter 25 at 1 min, Team 100 at 30s, Business 300 at 30s."""
    assert {plan: (limits.max_monitors, limits.min_interval_s) for plan, limits in PLAN_LIMITS.items()} == {
        "free": (10, 180),
        "starter": (25, 60),
        "team": (100, 30),
        "business": (300, 30),
    }


@pytest.mark.parametrize(
    ("value", "plan"), [("team", "team"), (" Business ", "business"), ("gold", "free"), (None, "free")]
)
def test_unknown_or_missing_plans_read_as_free(value: object, plan: Plan) -> None:
    """A stored plan name is normalized and anything unrecognized falls back to Free."""
    assert parse_plan(value) == plan


@pytest.mark.parametrize(("plan", "allowed", "refused"), [("free", 180, 60), ("starter", 60, 30)])
def test_interval_gate(plan: Plan, allowed: int, refused: int) -> None:
    """The plan's minimum is allowed and anything faster is refused."""
    check_interval(plan, allowed)
    with pytest.raises(PlanLimitExceededError):
        check_interval(plan, refused)


@pytest.mark.parametrize("plan", ["team", "business"])
def test_thirty_seconds_is_paid(plan: Plan) -> None:
    """Thirty-second checks are open to the Team and Business tiers."""
    check_interval(plan, 30)


def test_free_is_refused_a_custom_domain() -> None:
    """Free cannot attach a domain."""
    assert not allows_custom_domain("free")
    with pytest.raises(PlanLimitExceededError, match="free"):
        check_custom_domain("free", "status.acme.com")


@pytest.mark.parametrize("plan", ["starter", "team", "business"])
def test_paid_plans_may_attach_a_custom_domain(plan: Plan) -> None:
    """Every paid plan may attach a domain."""
    assert allows_custom_domain(plan)
    check_custom_domain(plan, "status.acme.com")


@pytest.mark.parametrize("plan", ["free", "starter", "team", "business"])
def test_no_domain_is_always_allowed(plan: Plan) -> None:
    """Having no domain, or removing one, passes on every plan."""
    check_custom_domain(plan, None)
