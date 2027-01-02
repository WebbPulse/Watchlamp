"""Who the browser sign-in case signs in as, and how it does so without recording a credential.

A local stack is seeded with a throwaway user named by two variables. A deployed stage has no
e2e user, so the case signs in as the first isolation test account. A missing account or browser
fails the case rather than skipping it, because a skipped sign-in check would let a broken sign-in ship.

The repository is public, so the case opens a browser context of its own with no tracing, and
every failure here names what went wrong without repeating a value that was typed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

import pytest
from webbpulse.e2e import LOCAL_ENVIRONMENT
from webbpulse.e2e.browser import BrowserFailure, browser_is_available, sign_in
from webbpulse.e2e.ephemeral import Credentials

from e2e.isolation_tenants import PREFIX_VARIABLE, TENANT_PARAMETERS, SsmReader, read_credential

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from playwright.sync_api import BrowserContext, Page, Response, Route
    from webbpulse.e2e import E2EEnvironment, LoginForm

LOCAL_EMAIL_VARIABLE: Final = "E2E_LOCAL_USER_EMAIL"
"""The variable naming the local stack's seeded user."""

LOCAL_PASSWORD_VARIABLE: Final = "E2E_LOCAL_USER_PASSWORD"  # noqa: S105
"""The variable holding the local stack's throwaway password."""

REFRESH_PATH: Final = "/api/auth/refresh"
"""The route a page load and an expired access token both renew the session through."""

LOGOUT_PATH: Final = "/api/auth/logout"
"""The route that ends the calling session and no other."""

MONITORS_PATH: Final = "/v1/monitors"
"""The tenant route the dashboard's first page reads."""

LOGIN_PATH: Final = "/api/auth/login"
"""The password sign-in route."""

SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
"""Methods that change nothing."""

OWN_SESSION_PATHS: Final = frozenset({LOGIN_PATH, REFRESH_PATH, LOGOUT_PATH})
"""The only routes the case may post to: each opens, renews or ends its own session."""


def browser_account(environment: str, environ: Mapping[str, str], ssm: Callable[[], SsmReader]) -> Credentials:
    """Return the account to sign in as, failing when a stage that should have one does not.

    Args:
        environment: The stage under test.
        environ: The process environment.
        ssm: Builds the SSM client, called only on a deployed stage.

    Returns:
        The account's email and password.
    """
    if environment == LOCAL_ENVIRONMENT:
        email = environ.get(LOCAL_EMAIL_VARIABLE, "").strip()
        password = environ.get(LOCAL_PASSWORD_VARIABLE, "")
        if not email or not password:
            pytest.fail(f"Set {LOCAL_EMAIL_VARIABLE} and {LOCAL_PASSWORD_VARIABLE} to the seeded local user.")
        return Credentials(email=email, password=password)
    prefix = environ.get(PREFIX_VARIABLE, "").strip().rstrip("/")
    if not prefix:
        pytest.fail(f"{PREFIX_VARIABLE} is unset on {environment}, so there is no account to sign in as.")
    credential = read_credential(ssm(), f"{prefix}/{TENANT_PARAMETERS[0]}")
    return Credentials(email=credential.email, password=credential.password.get_secret_value())


def require_browser(env: E2EEnvironment) -> None:
    """Fail when the run's browser is missing, which the plugin's own fixture would skip on.

    Args:
        env: The run's environment.
    """
    reason = browser_is_available(env.browser_name, headless=env.headless, channel=env.browser_channel)
    if reason:
        pytest.fail(f"The browser sign-in case has no browser: {reason}")


def end_own_session(context: BrowserContext, env: E2EEnvironment) -> None:
    """End the session a context holds, for a case that stopped before signing out.

    Playwright's own error for a failed request lists the headers it sent, the session cookie
    among them, so only its kind is reported.

    Args:
        context: The browser context holding the session.
        env: The run's environment.

    Raises:
        BrowserFailure: When the session could not be ended.
    """
    try:
        status = context.request.post(
            f"{env.api_base_url.rstrip('/')}{LOGOUT_PATH}", headers={"origin": env.web_base_url.rstrip("/")}
        ).status
    except Exception as error:
        msg = f"the case's own session could not be ended ({type(error).__name__})"
        raise BrowserFailure(msg) from None
    if status not in {HTTPStatus.OK, HTTPStatus.NO_CONTENT}:
        msg = f"ending the case's own session answered {status}"
        raise BrowserFailure(msg)


def sign_in_quietly(page: Page, form: LoginForm, env: E2EEnvironment, account: Credentials) -> None:
    """Sign in through the real form, reporting any failure without the values typed.

    Playwright's own error for a field it could not fill quotes the text it was filling.

    Args:
        page: The page to sign in on.
        form: The product's sign-in form.
        env: The run's environment.
        account: The account to sign in as.

    Raises:
        BrowserFailure: When the sign-in does not complete.
    """
    try:
        sign_in(page, form, env, account)
    except BrowserFailure:
        raise
    except Exception as error:
        msg = f"the sign-in form could not be completed ({type(error).__name__})"
        raise BrowserFailure(msg) from None


def stays_in_its_own_session(method: str, url: str) -> bool:
    """Tell whether a request reads, or opens, renews or ends the calling session alone.

    Args:
        method: The request's method.
        url: The request's URL.

    Returns:
        Whether the case may send it.
    """
    return method in SAFE_METHODS or (method == "POST" and urlsplit(url).path in OWN_SESSION_PATHS)


def confine_to_its_own_session(context: BrowserContext) -> None:
    """Abort every request that would change the account or end a session other than the case's.

    Args:
        context: The browser context to confine.
    """

    def answer(route: Route) -> None:
        """Let an allowed request through and abort any other.

        Args:
            route: The intercepted request.
        """
        if stays_in_its_own_session(route.request.method, route.request.url):
            route.continue_()
            return
        route.abort("blockedbyclient")

    context.route("**/*", answer)


@dataclass
class ExpiredOnce:
    """Answers the first read it sees as the gateway answers an expired token, then steps aside.

    Attributes:
        web_origin: The dashboard's origin, which the answer has to allow.
        answered: How many reads were refused.
    """

    web_origin: str
    answered: int = 0

    def __call__(self, route: Route) -> None:
        """Refuse the first GET and let every other request through.

        Args:
            route: The intercepted request.
        """
        if route.request.method != "GET" or self.answered:
            route.fallback()
            return
        self.answered += 1
        route.fulfill(
            status=int(HTTPStatus.UNAUTHORIZED),
            content_type="application/json",
            headers={
                "access-control-allow-origin": self.web_origin,
                "access-control-allow-credentials": "true",
            },
            body='{"message":"Unauthorized"}',
        )


@dataclass
class PageActivity:
    """Counts a page's loads and its session refreshes, by path and status only.

    Attributes:
        loads: How many documents finished loading.
        refreshes: The status of each refresh response.
    """

    loads: int = 0
    refreshes: list[int] = field(default_factory=list)

    def watch(self, page: Page) -> None:
        """Start counting on a page.

        Args:
            page: The page to watch.
        """
        page.on("load", self._loaded)
        page.on("response", self._responded)

    def _loaded(self, _page: Page) -> None:
        """Count one loaded document.

        Args:
            _page: The page, unused.
        """
        self.loads += 1

    def _responded(self, response: Response) -> None:
        """Record a refresh response's status.

        Args:
            response: The response.
        """
        if is_answer(response, "POST", REFRESH_PATH):
            self.refreshes.append(response.status)


def is_answer(response: Response, method: str, path: str) -> bool:
    """Tell whether a response answers one route.

    Args:
        response: The response.
        method: The request's method.
        path: The request's path.

    Returns:
        Whether both match.
    """
    return response.request.method == method and urlsplit(response.url).path == path
