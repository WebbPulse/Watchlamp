"""Page-load measurements for the shared page-budget gate.

Each case opens one page cold through the `page_budget` fixture from
`webbpulse.e2e.page_budget`, which throttles the browser to the fixed `slow4g` profile, waits
for the page's usable-content marker and appends one JSON line per load to
`PERF_RESULTS_PATH`. The shared e2e workflow holds the medians to `page-budget.json`, which
has no CI baseline yet, so every page is report-only until it is calibrated.

Only the anonymous dashboard landing page is measured. Signed-in pages wait on sign-in, and
the public status page needs a published page on a routed host, which staging does not have.
No case seeds or writes anything.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Literal, Protocol

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from webbpulse.e2e import E2EEnvironment
    from webbpulse.e2e.gate import GateCookies
    from webbpulse.e2e.page_budget import PageBudgetHarness

pytestmark = [pytest.mark.xdist_group("page_budget")]

DASHBOARD_MARKER: Final = "[data-testid=page-dashboard]"
"""The element the dashboard shell renders once it is usable."""

READY_TIMEOUT_MS: Final = 60_000.0
"""How long the dashboard may take to show its marker under throttling."""

VIEWPORT: Final = {"width": 1440, "height": 900}
"""The desktop viewport every measured load uses."""


class MeasuredContext(Protocol):
    """The part of a Playwright browser context this module drives."""

    def add_cookies(self, cookies: Sequence[Mapping[str, object]]) -> None:
        """Set cookies on every page the context opens.

        Args:
            cookies: The cookies, as Playwright's cookie mappings.
        """

    def close(self) -> None:
        """Close the context and every page in it."""


class ContextFactory(Protocol):
    """The part of a Playwright browser this module drives."""

    def new_context(self, *, base_url: str, viewport: Mapping[str, int]) -> MeasuredContext:
        """Open a fresh context.

        Args:
            base_url: The origin relative routes resolve against.
            viewport: The page size.

        Returns:
            The context.
        """
        ...


class MarkerLocator(Protocol):
    """The part of a Playwright locator this module drives."""

    def wait_for(self, *, state: Literal["visible"], timeout: float) -> None:
        """Wait until the located element reaches `state`.

        Args:
            state: The state to wait for.
            timeout: How long to wait, in milliseconds.
        """


class MeasuredPage(Protocol):
    """The part of a Playwright page this module drives."""

    def locator(self, selector: str) -> MarkerLocator:
        """Locate elements by selector.

        Args:
            selector: The selector.

        Returns:
            The locator.
        """
        ...


@pytest.fixture(scope="module")
def anonymous_context(
    browser: ContextFactory,
    e2e_env: E2EEnvironment,
    gate_cookies: GateCookies | None,
) -> Iterator[MeasuredContext]:
    """One anonymous browser context on the web origin, carrying the staging gate cookies.

    The context has no tracing, so the measured loads pay for nothing the harness did not ask for.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.

    Yields:
        The context.
    """
    context = browser.new_context(base_url=e2e_env.web_base_url, viewport=VIEWPORT)
    if gate_cookies is not None:
        context.add_cookies(gate_cookies.as_playwright_cookies())
    try:
        yield context
    finally:
        context.close()


def dashboard_is_ready(page: MeasuredPage) -> None:
    """Wait until the dashboard shell shows its marker.

    Args:
        page: The page being measured.
    """
    page.locator(DASHBOARD_MARKER).wait_for(state="visible", timeout=READY_TIMEOUT_MS)


def test_dashboard_load_is_measured(anonymous_context: MeasuredContext, page_budget: PageBudgetHarness) -> None:
    """The dashboard landing page reaches its shell, and each load is recorded for the gate.

    Args:
        anonymous_context: The anonymous browser context.
        page_budget: The shared page-load harness.
    """
    page_budget.record(anonymous_context, "/", dashboard_is_ready, name="dashboard")
