"""Page-load measurements for the shared page-budget gate.

Each case opens one page cold through the `page_budget` fixture from
`webbpulse.e2e.page_budget`, which throttles the browser to the fixed `slow4g` profile, waits
for the page's usable-content marker and appends one JSON line per load to
`PERF_RESULTS_PATH`. The shared e2e workflow holds the medians to `page-budget.json`, which
has no CI baseline yet, so every page is report-only until it is calibrated.

Only what an anonymous visitor to the dashboard gets is measured: the redirect to the sign-in
page. Signed-in pages wait on an e2e user, and the public status page needs a published page
on a routed host, which staging does not have. No case seeds or writes anything.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from e2e.sign_in_page import SIGN_IN_MARKER

if TYPE_CHECKING:
    from collections.abc import Iterator

    from playwright.sync_api import Browser, BrowserContext, Page, ViewportSize
    from webbpulse.e2e import E2EEnvironment
    from webbpulse.e2e.gate import GateCookies
    from webbpulse.e2e.page_budget import PageBudgetHarness

pytestmark = [pytest.mark.xdist_group("page_budget")]

READY_TIMEOUT_MS: Final = 60_000.0
"""How long the sign-in page may take to show its marker under throttling."""

VIEWPORT: Final[ViewportSize] = {"width": 1440, "height": 900}
"""The desktop viewport every measured load uses."""


def add_gate_cookies(context: BrowserContext, gate_cookies: GateCookies) -> None:
    """Set the staging gate cookies on every page the context opens.

    The cookies are restated field by field because `GateCookies` returns untyped dicts and
    Playwright does not export its cookie type; PLAT-853 types them at the source.

    Args:
        context: The browser context.
        gate_cookies: The staging web gate cookies.
    """
    context.add_cookies(
        [
            {
                "name": cookie["name"],
                "value": cookie["value"],
                "domain": cookie["domain"],
                "path": cookie["path"],
                "expires": cookie["expires"],
                "httpOnly": cookie["httpOnly"],
                "secure": cookie["secure"],
                "sameSite": cookie["sameSite"],
            }
            for cookie in gate_cookies.as_playwright_cookies()
        ]
    )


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
    context = browser.new_context(base_url=e2e_env.web_base_url, viewport=VIEWPORT)
    if gate_cookies is not None:
        add_gate_cookies(context, gate_cookies)
    try:
        yield context
    finally:
        context.close()


def sign_in_is_ready(page: Page) -> None:
    """Wait until the sign-in page shows its marker.

    Args:
        page: The page being measured.
    """
    page.locator(SIGN_IN_MARKER).wait_for(state="visible", timeout=READY_TIMEOUT_MS)


def test_dashboard_load_is_measured(anonymous_context: BrowserContext, page_budget: PageBudgetHarness) -> None:
    """An anonymous visit to the dashboard reaches the sign-in page, and each load is recorded for the gate.

    Args:
        anonymous_context: The anonymous browser context.
        page_budget: The shared page-load harness.
    """
    page_budget.record(anonymous_context, "/", sign_in_is_ready, name="dashboard")
