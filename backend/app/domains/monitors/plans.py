"""Plan entitlements: monitors, check intervals, custom domains and member seats.

The tiers and quotas are the UPTM-2 pricing decision: Free, Starter, Team and Business.
Custom status page domains are a paid feature: every plan but Free may attach one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

Plan = Literal["free", "starter", "team", "business"]

DEFAULT_PLAN: Final[Plan] = "free"
"""The plan of an org with no plan recorded, until billing writes one."""


@dataclass(frozen=True, slots=True)
class PlanLimits:
    """What one plan allows for monitors.

    Attributes:
        max_monitors: The most monitors an org on the plan may hold.
        min_interval_s: The shortest check interval, in seconds, the plan may use.
    """

    max_monitors: int
    min_interval_s: int


PLAN_LIMITS: Final[Mapping[Plan, PlanLimits]] = {
    "free": PlanLimits(max_monitors=10, min_interval_s=180),
    "starter": PlanLimits(max_monitors=25, min_interval_s=60),
    "team": PlanLimits(max_monitors=100, min_interval_s=30),
    "business": PlanLimits(max_monitors=300, min_interval_s=30),
}

CUSTOM_DOMAINS: Final[Mapping[Plan, bool]] = {
    "free": False,
    "starter": True,
    "team": True,
    "business": True,
}

MAX_SEATS: Final[Mapping[Plan, int | None]] = {
    "free": 1,
    "starter": 3,
    "team": 10,
    "business": None,
}
"""The most members an org may hold on each plan, None where the plan sets no limit."""

_PLANS_BY_NAME: Final[Mapping[str, Plan]] = {plan: plan for plan in PLAN_LIMITS}


class PlanLimitExceededError(Exception):
    """A write would take an org past what its plan allows."""


def parse_plan(value: object) -> Plan:
    """Read a stored plan name, falling back to the default for anything unknown.

    Args:
        value: The stored value, normally a plan name string.

    Returns:
        The plan it names, or `DEFAULT_PLAN` when it names none.
    """
    if isinstance(value, str):
        return _PLANS_BY_NAME.get(value.strip().lower(), DEFAULT_PLAN)
    return DEFAULT_PLAN


def check_interval(plan: Plan, interval_s: int) -> None:
    """Refuse an interval shorter than the plan allows.

    Args:
        plan: The org's plan.
        interval_s: The requested check interval in seconds.

    Raises:
        PlanLimitExceededError: When the interval is below the plan's minimum.
    """
    minimum = PLAN_LIMITS[plan].min_interval_s
    if interval_s < minimum:
        msg = f"The {plan} plan checks at most every {minimum} seconds."
        raise PlanLimitExceededError(msg)


def allows_custom_domain(plan: Plan) -> bool:
    """Report whether a plan may attach a custom domain to a status page.

    Args:
        plan: The org's plan.

    Returns:
        True on every paid plan.
    """
    return CUSTOM_DOMAINS[plan]


def check_custom_domain(plan: Plan, custom_domain: str | None) -> None:
    """Refuse a custom domain on a plan that does not include one.

    Removing a domain is always allowed, so an org that drops to Free can still clear it.

    Args:
        plan: The org's plan.
        custom_domain: The hostname being attached, or None when none is.

    Raises:
        PlanLimitExceededError: When a domain is attached on a plan without the feature.
    """
    if custom_domain is not None and not allows_custom_domain(plan):
        msg = f"Custom domains are not included in the {plan} plan."
        raise PlanLimitExceededError(msg)
