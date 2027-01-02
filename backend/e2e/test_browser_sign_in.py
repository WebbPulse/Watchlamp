"""A person signs in through the dashboard and stays signed in, against the real API and issuer.

Nothing about the session is mocked: the password goes through the form, the issuer signs the
token, and the page holds the cookie the issuer set. The one thing staged is the answer that
makes the page renew its token early, because an access token outlives the run.

On a deployed stage the account is shared with the HTTP cases. This case signs in once, signs out only
its own session, and its browser refuses any request that would reach further.
"""

from __future__ import annotations

import os
from http import HTTPStatus
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

import pytest

from e2e.browser_sign_in import (
    LOGOUT_PATH,
    MONITORS_PATH,
    REFRESH_PATH,
    ExpiredOnce,
    PageActivity,
    browser_account,
    confine_to_its_own_session,
    end_own_session,
    is_answer,
    require_browser,
    sign_in_quietly,
)
from e2e.test_page_load_performance import add_gate_cookies

if TYPE_CHECKING:
    from collections.abc import Iterator

    from playwright.sync_api import Browser, Page
    from webbpulse.e2e import E2EEnvironment, LoginForm
    from webbpulse.e2e.ephemeral import Credentials
    from webbpulse.e2e.gate import GateCookies

pytestmark = [pytest.mark.xdist_group("isolation")]

SETTLE_MS: Final = 2_000
"""How long the page is watched at the end for a reload nobody asked for."""


@pytest.fixture
def account(request: pytest.FixtureRequest, e2e_env: E2EEnvironment) -> Credentials:
    """Return the account this stage signs in as, failing when it has none.

    Args:
        request: The running test's request, which builds the AWS session only when needed.
        e2e_env: The run's environment.

    Returns:
        The account.
    """
    return browser_account(
        e2e_env.environment, os.environ, lambda: request.getfixturevalue("boto3_session").client("ssm")
    )


@pytest.fixture
def unrecorded_page(
    request: pytest.FixtureRequest, account: Credentials, e2e_env: E2EEnvironment, gate_cookies: GateCookies | None
) -> Iterator[Page]:
    """Open a page in a context that records no trace, video, HAR, storage state or screenshot.

    Whatever the case's outcome, the session it opened is ended before the context closes.

    Args:
        request: The running test's request, which starts the browser once it is known to exist.
        account: The account, resolved first so a stage without one never opens a page.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.

    Yields:
        The page.
    """
    _ = account
    require_browser(e2e_env)
    browser: Browser = request.getfixturevalue("browser")
    context = browser.new_context(base_url=e2e_env.web_base_url)
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    if gate_cookies is not None:
        add_gate_cookies(context, gate_cookies)
    try:
        confine_to_its_own_session(context)
        yield context.new_page()
        end_own_session(context, e2e_env)
    finally:
        context.close()


def test_a_password_sign_in_survives_a_reload_and_a_token_refresh(
    unrecorded_page: Page, login_form: LoginForm, e2e_env: E2EEnvironment, account: Credentials
) -> None:
    """Sign in, reload, renew an expired token, and sign out, with no load the case did not ask for.

    Args:
        unrecorded_page: A page that records nothing.
        login_form: The dashboard's sign-in form.
        e2e_env: The run's environment.
        account: The account to sign in as.
    """
    page = unrecorded_page
    sign_in_quietly(page, login_form, e2e_env, account)
    activity = PageActivity()
    activity.watch(page)

    with page.expect_response(lambda response: is_answer(response, "GET", MONITORS_PATH) and response.ok):
        page.reload()
    page.wait_for_selector(login_form.signed_in_marker, state="visible")
    assert activity.refreshes == [HTTPStatus.OK], "a reload did not restore the session with one refresh"

    web = urlsplit(e2e_env.web_base_url)
    expired = ExpiredOnce(web_origin=f"{web.scheme}://{web.netloc}")
    page.route(lambda url: urlsplit(url).path == MONITORS_PATH, expired)
    with page.expect_response(lambda response: is_answer(response, "GET", MONITORS_PATH) and response.ok):
        page.reload()
    page.wait_for_selector(login_form.signed_in_marker, state="visible")
    page.wait_for_timeout(SETTLE_MS)
    assert expired.answered == 1, f"the page never read {MONITORS_PATH}"
    assert activity.refreshes == [HTTPStatus.OK] * 3, f"an expired token was not renewed through {REFRESH_PATH}"
    assert activity.loads == 2, "the page loaded again by itself"
    assert page.locator(login_form.submit).count() == 0, "the session ended"

    with page.expect_response(lambda response: is_answer(response, "POST", LOGOUT_PATH)) as ended:
        page.click(login_form.sign_out)
    assert ended.value.ok, "signing out did not end the session"
    page.wait_for_selector(login_form.signed_out_marker, state="visible")
