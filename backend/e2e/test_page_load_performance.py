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

from typing import TYPE_CHECKING, Final

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

    from playwright._impl._api_structures import SetCookieParam
    from playwright.sync_api import Browser, BrowserContext, Page
    from webbpulse.e2e import E2EEnvironment
    from webbpulse.e2e.gate import GateCookies
    from webbpulse.e2e.page_budget import PageBudgetHarness

pytestmark = [pytest.mark.xdist_group("page_budget")]

DASHBOARD_MARKER: Final = "[data-testid=page-dashboard]"
"""The element the dashboard shell renders once it is usable."""

READY_TIMEOUT_MS: Final = 60_000.0
"""How long the dashboard may take to show its marker under throttling."""


def gate_cookie_params(gate_cookies: GateCookies) -> list[SetCookieParam]:
    """Turn the minted gate session into the cookies Playwright sets on a context.

    They are scoped to the cookie domain with a leading dot, as the login Lambda sets them, so
    every host under the staging apex sends them.

    Args:
        gate_cookies: The minted gate session.

    Returns:
        One cookie per gate value.
    """
    domain = gate_cookies.domain if gate_cookies.domain.startswith(".") else f".{gate_cookies.domain}"
    return [
        {
            "name": name,
            "value": value,
            "domain": domain,
            "path": "/",
            "expires": float(gate_cookies.expires),
            "httpOnly": True,
            "secure": True,
            "sameSite": "Lax",
        }
        for name, value in gate_cookies.values.items()
    ]


@pytest.fixture(scope="module")
def anonymous_context(
    browser: Browser,
    e2e_env: E2EEnvironment,
    gate_cookies: GateCookies | None,
) -> Iterator[BrowserContext]:
    """One anonymous browser context on the web origin, carrying the staging gate cookies.

    The context has no tracing, so the measured loads pay for nothing the harness did not ask for.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.

    Yields:
        The context.
    """
    context = browser.new_context(base_url=e2e_env.web_base_url, viewport={"width": 1440, "height": 900})
    if gate_cookies is not None:
        context.add_cookies(gate_cookie_params(gate_cookies))
    try:
        yield context
    finally:
        context.close()


def dashboard_is_ready(page: Page) -> None:
    """Wait until the dashboard shell shows its marker.

    Args:
        page: The page being measured.
    """
    page.locator(DASHBOARD_MARKER).wait_for(state="visible", timeout=READY_TIMEOUT_MS)


def test_dashboard_load_is_measured(anonymous_context: BrowserContext, page_budget: PageBudgetHarness) -> None:
    """The dashboard landing page reaches its shell, and each load is recorded for the gate.

    Args:
        anonymous_context: The anonymous browser context.
        page_budget: The shared page-load harness.
    """
    page_budget.record(anonymous_context, "/", dashboard_is_ready, name="dashboard")
