"""Fixtures the `webbpulse.e2e` plugin cannot know about Watchlamp.

The OpenAPI document is built from the same factory the deployed function uses, so it
describes exactly the commit under test. The dashboard sits behind sign-in, but no environment
has an e2e user, so every plugin case that signs in, mints a token or writes is skipped and the
browser cases prove what an anonymous visitor gets. Watchlamp's own isolation and email
confirmation cases sign in as the isolation test accounts instead.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest
from webbpulse.e2e import (
    LOCAL_ENVIRONMENT,
    ExpectUrl,
    ExpectVisible,
    Goto,
    Journey,
    LoginForm,
    RouteSpec,
    build_openapi_document,
)

from e2e.page_load import page_load_filter
from e2e.sign_in_page import SIGN_IN_MARKER, SIGN_IN_PATH

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from webbpulse.e2e import E2EEnvironment

pytest_plugins = ["webbpulse.e2e", "webbpulse.e2e.page_budget"]

DOCUMENT_SETTINGS: Final = {
    "AWS_DEFAULT_REGION": "us-west-2",
    "DYNAMODB_TABLE_PREFIX": "watchlamp-e2e-document",
    "ENVIRONMENT": "test",
    "LOG_LEVEL": "WARNING",
}
"""Watchlamp's own settings that let the app factory build without AWS."""

NO_E2E_USER_REASON: Final = "Watchlamp has no e2e user, so there is nobody to sign in as and nothing to write."

SIGN_IN_FIXTURES: Final = frozenset(
    {"api", "user_session", "stepped_up_session", "credentials", "ephemeral_user", "admin_mint_token", "minted_subject"}
)
"""Plugin fixtures that sign in or mint."""

E2E_USER_GROUPS: Final = frozenset({"TestIdentity"})
"""Plugin groups skipped whole, because they exercise identity as the e2e user."""

SCHEMA_ONLY_PATHS: Final = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})
"""Paths FastAPI adds for its own documentation, which the gateway does not route."""


def e2e_openapi_document() -> dict[str, object]:
    """Build the deployed commit's OpenAPI document, read at collection time.

    Returns:
        The document, without FastAPI's own documentation paths.
    """
    from app.settings import reset_settings_cache  # noqa: PLC0415
    from app.wiring import build_app  # noqa: PLC0415

    reset_settings_cache()
    try:
        document = build_openapi_document(build_app, **DOCUMENT_SETTINGS)
    finally:
        reset_settings_cache()
    paths = {path: item for path, item in document.get("paths", {}).items() if path not in SCHEMA_ONLY_PATHS}
    return {"openapi": "3.1.0", "info": dict(document.get("info", {})), "paths": paths}


@pytest.fixture(scope="session")
def openapi_document() -> Mapping[str, object]:
    """Return the deployed commit's OpenAPI document.

    Returns:
        The document.
    """
    return e2e_openapi_document()


@pytest.fixture(scope="session")
def cors_request_headers() -> tuple[str, ...]:
    """Return the header names `@webbpulse/api-client` sends on a cross-origin request.

    Returns:
        The lower-case header names.
    """
    return ("authorization", "content-type", "x-request-id", "x-retry-attempt")


@pytest.fixture(scope="session")
def page_budget_request_filter(e2e_env: E2EEnvironment) -> Callable[[str, str], bool]:
    """Count the web origin's own requests as well as the API's, since the dashboard calls no API yet.

    Args:
        e2e_env: The run's environment.

    Returns:
        The request filter the page-budget harness records with.
    """
    return page_load_filter(e2e_env.api_base_url, e2e_env.web_base_url)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip every plugin case that signs in, mints or writes.

    Args:
        config: The pytest configuration, unused.
        items: The collected cases.
    """
    _ = config
    skip = pytest.mark.skip(reason=NO_E2E_USER_REASON)
    for item in items:
        group = getattr(getattr(item, "cls", None), "__name__", "")
        fixtures = set(getattr(item, "fixturenames", ()))
        if group in E2E_USER_GROUPS or fixtures & SIGN_IN_FIXTURES or item.get_closest_marker("e2e_writes"):
            item.add_marker(skip)


def pytest_e2e_cleanup(env: E2EEnvironment, phase: str, created: Sequence[object]) -> None:
    """Clean up nothing, because the one case that writes deletes what it creates.

    Args:
        env: The environment under test, unused.
        phase: The cleanup phase, unused.
        created: What the plugin's cases created, always empty.
    """
    _ = (env, phase, created)


def pytest_e2e_login_form(env: E2EEnvironment) -> LoginForm:
    """Describe the sign-in form, whose path is where the guard sends an anonymous visitor.

    Args:
        env: The environment under test, unused.

    Returns:
        The sign-in form.
    """
    _ = env
    return LoginForm(
        path=SIGN_IN_PATH,
        email=f"{SIGN_IN_MARKER} input[name=email]",
        password=f"{SIGN_IN_MARKER} input[name=password]",
        submit=f"{SIGN_IN_MARKER} button[type=submit]",
        signed_in_marker="[data-testid=page-dashboard] .wl-sign-out",
        sign_out="[data-testid=page-dashboard] .wl-sign-out",
        signed_out_marker=SIGN_IN_MARKER,
        guest_redirect="/monitors",
    )


def pytest_e2e_routes(env: E2EEnvironment) -> list[RouteSpec]:
    """Declare the dashboard behind its guard and the sign-in page in front of it.

    The sign-in route keeps the plugin's default mount point, because the render case reads
    it before the first session check has necessarily settled. The journey is what waits for
    the sign-in page itself.

    Args:
        env: The environment under test, unused.

    Returns:
        The dashboard's routes.
    """
    _ = env
    return [
        RouteSpec(path="/", access="protected", root_locator="[data-testid=page-dashboard]"),
        RouteSpec(path=SIGN_IN_PATH, access="guest-only"),
    ]


def pytest_e2e_journeys(env: E2EEnvironment) -> list[Journey]:
    """Declare the one flow an anonymous visitor takes, from the dashboard to the sign-in page.

    Args:
        env: The environment under test, unused.

    Returns:
        The journeys.
    """
    _ = env
    return [
        Journey(
            name="an anonymous visitor to the dashboard is asked to sign in",
            signed_in=False,
            steps=[Goto("/"), ExpectVisible(SIGN_IN_MARKER), ExpectUrl(SIGN_IN_PATH)],
        ),
    ]


def pytest_e2e_expected_unavailable(env: E2EEnvironment) -> dict[tuple[str, str], str]:
    """Declare the Linear callback's 503 on the local stack, which has no dashboard URL.

    Deployed stages set `DASHBOARD_URL`, so the callback redirects there and nothing is declared.

    Args:
        env: The environment under test.

    Returns:
        The routes expected to answer 503 on this stage, keyed by method and path.
    """
    if env.environment != LOCAL_ENVIRONMENT:
        return {}
    return {
        ("GET", "/v1/integrations/linear/callback"): (
            "LINEAR_UNAVAILABLE: the local stack sets no DASHBOARD_URL for the Linear callback to forward to"
        ),
    }
