"""The browser sign-in case fails without an account, and never repeats what it typed."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final, Self, cast

import pytest
from webbpulse.e2e import E2EEnvironment
from webbpulse.e2e.browser import BrowserFailure
from webbpulse.e2e.ephemeral import Credentials

from e2e import browser_sign_in
from e2e.browser_sign_in import (
    LOCAL_EMAIL_VARIABLE,
    LOCAL_PASSWORD_VARIABLE,
    browser_account,
    end_own_session,
    require_browser,
    sign_in_quietly,
    stays_in_its_own_session,
)
from e2e.isolation_tenants import PREFIX_VARIABLE

if TYPE_CHECKING:
    from collections.abc import Mapping

    from e2e.isolation_tenants import SsmReader

TYPED: Final = "synthetic-" + "x" * 30


class _Parameters:
    """An SSM client holding both isolation accounts."""

    def __init__(self) -> None:
        """Start with nothing read."""
        self.read: list[str] = []

    def get_parameter(self, *, Name: str, WithDecryption: bool) -> Mapping[str, Mapping[str, object]]:  # noqa: N803
        """Read one parameter.

        Args:
            Name: The parameter's full name.
            WithDecryption: Whether to decrypt it, unused.

        Returns:
            The response.
        """
        _ = WithDecryption
        self.read.append(Name)
        return {"Parameter": {"Value": json.dumps({"email": "a@isolation.invalid", "password": TYPED})}}


def _no_ssm() -> SsmReader:
    """Stand in for a client nothing should ask for."""
    pytest.fail("SSM was read")


@pytest.mark.parametrize(
    "environ", [{}, {LOCAL_EMAIL_VARIABLE: "a@e2e.invalid"}, {LOCAL_PASSWORD_VARIABLE: TYPED}]
)
def test_a_local_stack_without_its_user_fails(environ: dict[str, str]) -> None:
    """A local stack missing either half of its user fails the case rather than skipping it.

    Args:
        environ: The process environment.
    """
    with pytest.raises(pytest.fail.Exception, match=LOCAL_EMAIL_VARIABLE):
        browser_account("local", environ, _no_ssm)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_a_deployed_stage_without_its_accounts_fails(environment: str) -> None:
    """A deployed stage with no isolation accounts fails the case rather than skipping it.

    Args:
        environment: The stage.
    """
    with pytest.raises(pytest.fail.Exception, match=PREFIX_VARIABLE):
        browser_account(environment, {}, _no_ssm)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_a_deployed_stage_signs_in_as_the_first_isolation_account(environment: str) -> None:
    """A deployed stage reads one account, the first.

    Args:
        environment: The stage.
    """
    ssm = _Parameters()

    account = browser_account(environment, {PREFIX_VARIABLE: f"/watchlamp-{environment}/e2e/isolation/"}, lambda: ssm)

    assert ssm.read == [f"/watchlamp-{environment}/e2e/isolation/tenant-a"]
    assert account.email == "a@isolation.invalid"
    assert TYPED not in repr(account)


def test_a_missing_browser_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run without its browser fails the case rather than skipping it.

    Args:
        monkeypatch: Replaces the browser probe.
    """

    def absent(*_args: object, **_kwargs: object) -> str:
        """Report a missing browser.

        Args:
            _args: The browser's name, unused.
            _kwargs: How it would launch, unused.

        Returns:
            The reason.
        """
        return "chromium is not installed"

    monkeypatch.setattr(browser_sign_in, "browser_is_available", absent)
    with pytest.raises(pytest.fail.Exception, match="chromium is not installed"):
        require_browser(E2EEnvironment(environment="staging", api_base_url="https://api.invalid"))


class _Refusing:
    """A browser context whose requests fail the way Playwright's do."""

    @property
    def request(self) -> Self:
        """Stand in for the context's request client."""
        return self

    def post(self, _url: str, **_kwargs: object) -> None:
        """Fail with an error that quotes the cookie it sent.

        Args:
            _url: The address, unused.
            _kwargs: The request's options, unused.

        Raises:
            ConnectionError: Always.
        """
        msg = f"connect ECONNREFUSED, cookie: session={TYPED}"
        raise ConnectionError(msg)


def test_a_session_that_cannot_be_ended_fails_without_quoting_its_cookie() -> None:
    """A failed sign-out fails the run and reports only the kind of error."""
    env = E2EEnvironment(environment="staging", api_base_url="https://api.invalid")
    with pytest.raises(BrowserFailure) as failure:
        end_own_session(cast("Any", _Refusing()), env)

    assert TYPED not in str(failure.getrepr(style="long", chain=True, funcargs=True))
    assert "ConnectionError" in str(failure.value)


@pytest.mark.parametrize(
    ("method", "path", "allowed"),
    [
        ("GET", "/v1/monitors", True),
        ("POST", "/api/auth/login", True),
        ("POST", "/api/auth/refresh", True),
        ("POST", "/api/auth/logout", True),
        ("POST", "/api/auth/logout-all", False),
        ("POST", "/api/auth/sessions/revoke-others", False),
        ("PATCH", "/api/auth/password", False),
        ("DELETE", "/v1/monitors/one", False),
        ("POST", "/v1/monitors", False),
    ],
)
def test_the_case_can_only_reach_its_own_session(method: str, path: str, allowed: bool) -> None:  # noqa: FBT001
    """Reads and the session's own routes pass; anything wider never leaves the browser.

    Args:
        method: The request's method.
        path: The request's path.
        allowed: Whether it may be sent.
    """
    assert stays_in_its_own_session(method, f"https://api.invalid{path}") is allowed


def test_a_form_that_cannot_be_filled_does_not_quote_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """The browser's own error quotes the text it was typing, so only its kind is reported.

    Args:
        monkeypatch: Replaces the shared sign-in helper.
    """

    def refuse(*_args: object) -> None:
        """Fail the way Playwright does when a field is not editable.

        Args:
            _args: The helper's arguments, unused.

        Raises:
            TimeoutError: Always.
        """
        msg = f'Page.fill: Timeout exceeded. fill("{TYPED}")'
        raise TimeoutError(msg)

    monkeypatch.setattr(browser_sign_in, "sign_in", refuse)
    unused = cast("Any", None)
    with pytest.raises(BrowserFailure) as failure:
        sign_in_quietly(unused, unused, unused, Credentials(email="a@isolation.invalid", password=TYPED))

    assert TYPED not in str(failure.getrepr(style="long", chain=True, funcargs=True))
    assert "TimeoutError" in str(failure.value)
