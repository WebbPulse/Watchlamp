"""Tests for which shared e2e cases are skipped because Watchlamp has no e2e user."""

from __future__ import annotations

import pytest
from webbpulse.e2e import suite

from e2e.conftest import pytest_collection_modifyitems


@pytest.fixture
def skipped_by_name(request: pytest.FixtureRequest) -> dict[str, bool]:
    """Collect the shared identity group and run the e2e collection hook over it.

    Args:
        request: The running test's request, whose session the group is collected under.

    Returns:
        Whether each case is skipped, by case name.
    """
    module = pytest.Module.from_parent(request.session, path=request.path)
    module.obj = suite
    group = pytest.Class.from_parent(module, name=suite.TestIdentity.__name__)
    items = [item for item in group.collect() if isinstance(item, pytest.Item)]
    pytest_collection_modifyitems(request.config, items)
    return {item.name: item.get_closest_marker("skip") is not None for item in items}


def test_only_the_anonymous_identity_case_runs(skipped_by_name: dict[str, bool]) -> None:
    """The JWKS check needs nobody signed in, so it runs while every other identity case is skipped."""
    running = [name for name, skipped in skipped_by_name.items() if not skipped]

    assert running == ["test_jwks_is_reachable_without_the_gate_header"]
    assert len(skipped_by_name) > 1
