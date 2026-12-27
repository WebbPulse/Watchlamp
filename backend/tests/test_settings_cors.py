"""A local stack answers the browser's CORS preflight; a deployed one leaves it to the gateway."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.testclient import TestClient

from app.settings import LOCAL_DEV_ORIGINS, Settings
from app.wiring import build_app

if TYPE_CHECKING:
    import pytest

DASHBOARD_ORIGIN = "http://127.0.0.1:5173"


def _preflight(client: TestClient) -> tuple[int, str | None]:
    """Send the dashboard's preflight for a tenant write.

    Args:
        client: A test client over the app under test.

    Returns:
        The status code and the allowed origin the app answered with.
    """
    response = client.options(
        "/v1/alert-sinks",
        headers={
            "origin": DASHBOARD_ORIGIN,
            "access-control-request-method": "POST",
            "access-control-request-headers": "authorization, content-type",
        },
    )
    return response.status_code, response.headers.get("access-control-allow-origin")


def test_a_local_environment_allows_the_dev_origins() -> None:
    """Explicitly local settings carry every dashboard and status page dev origin."""
    settings = Settings(environment="local", cors_allow_origins=[])
    assert set(settings.cors_allow_origins) >= set(LOCAL_DEV_ORIGINS)


def test_a_deployed_environment_adds_no_dev_origin() -> None:
    """Staging and production allow only the origins they are configured with."""
    settings = Settings(environment="staging", cors_allow_origins=[])
    assert set(settings.cors_allow_origins).isdisjoint(LOCAL_DEV_ORIGINS)


def test_a_local_app_answers_the_dashboard_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    """The local stack has no gateway, so the app itself allows the dashboard's preflight.

    Args:
        monkeypatch: Sets the environment the app's settings are read from.
    """
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)
    assert _preflight(TestClient(build_app(settings=Settings()))) == (200, DASHBOARD_ORIGIN)
