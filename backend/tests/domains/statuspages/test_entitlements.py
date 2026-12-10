"""The paid-tier gate on custom domains."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app.domains.monitors.plans import PlanLimitExceededError
from app.domains.statuspages.entitlements import allows_custom_domain, check_custom_domain

if TYPE_CHECKING:
    from app.domains.monitors.plans import Plan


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
