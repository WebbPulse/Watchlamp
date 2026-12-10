"""Which plans may serve a status page on the tenant's own domain.

Custom domains are a paid feature: every plan but Free may attach one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from app.domains.monitors.plans import PlanLimitExceededError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.domains.monitors.plans import Plan

CUSTOM_DOMAINS: Final[Mapping[Plan, bool]] = {
    "free": False,
    "starter": True,
    "team": True,
    "business": True,
}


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
