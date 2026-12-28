"""The Linear install routes: the signed authorize URL, the forwarding callback and the redeem."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from app.domains.alerts.linear import issue_install_state
from app.domains.alerts.linear_client import LinearApp, LinearHttp, linear_state_key
from app.domains.alerts.linear_router import get_dashboard_url, get_linear_app, get_linear_http
from app.domains.alerts.repository import alert_sink_repository
from app.domains.alerts.sealing import sink_sealer
from app.settings import get_settings, reset_settings_cache
from tests.domains.alerts.test_linear_sink import FakeLinear, _data, _error
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table

A = auth_headers(ORG_A)
BASE = "/v1/integrations/linear"
DASHBOARD = "https://app.staging.watchlamp.dev"
REDIRECT = "https://api.staging.watchlamp.dev/v1/integrations/linear/callback"
NOW = 1_796_000_000
ONE_TEAM = {"teams": {"nodes": [{"id": "team-1", "key": "ENG", "name": "Engineering"}]}}
TWO_TEAMS = {
    "teams": {
        "nodes": [
            {"id": "team-2", "key": "OPS", "name": "Operations"},
            {"id": "team-1", "key": "ENG", "name": "Engineering"},
        ]
    }
}


@pytest.fixture(autouse=True)
def master_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give the app an in-memory envelope master key.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        Nothing; the settings cache is reset on either side.
    """
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    yield
    reset_settings_cache()


def _tokens(_form: dict[str, Any]) -> httpx.Response:
    """Answer a code exchange with a token pair.

    Args:
        _form: The token request's form.

    Returns:
        The answer.
    """
    return httpx.Response(200, json={"access_token": "lin_access_SECRET", "refresh_token": "lin_refresh_SECRET"})


@pytest.fixture
def linear() -> FakeLinear:
    """Return a fake Linear that redeems codes and sees one team.

    Returns:
        The fake.
    """
    return FakeLinear({"token": _tokens, "WatchlampTeams": _data(ONE_TEAM)})


@pytest.fixture
def api(client: TestClient, table: Table, linear: FakeLinear) -> Iterator[TestClient]:
    """Return the client with the Linear app configured and Linear faked.

    Args:
        client: The test client.
        table: The created single table.
        linear: The fake Linear.

    Yields:
        The client.
    """
    _ = table
    app: Any = client.app
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_linear_app: lambda: LinearApp("client-id", lambda: SecretStr("client-secret"), REDIRECT),
        get_linear_http: lambda: LinearHttp(linear.transport()),
        get_dashboard_url: lambda: DASHBOARD,
    }
    app.dependency_overrides.update(overrides)
    yield client
    for dependency in overrides:
        app.dependency_overrides.pop(dependency, None)


def _state(org_id: str = ORG_A) -> str:
    """Sign a fresh state for an org with the deployment's key.

    Args:
        org_id: The org.

    Returns:
        The state.
    """
    key = linear_state_key(get_settings())
    assert key is not None
    return issue_install_state(key, org_id, int(time.time()))


def test_install_returns_a_consent_url_signed_for_the_callers_org(api: TestClient) -> None:
    """The authorize URL names the app, the registered callback and a state for this org."""
    response = api.post(f"{BASE}/install", headers=A)

    assert response.status_code == 200
    query = parse_qs(urlsplit(response.json()["authorize_url"]).query)
    assert query["client_id"] == ["client-id"]
    assert query["redirect_uri"] == [REDIRECT]
    complete = api.post(f"{BASE}/complete", json={"code": "c", "state": query["state"][0]}, headers=A)
    assert complete.status_code == 201


def test_install_is_refused_when_the_app_is_not_configured(client: TestClient, table: Table) -> None:
    """With no client id the install cannot start."""
    _ = table
    app: Any = client.app
    app.dependency_overrides[get_linear_app] = lambda: LinearApp("", lambda: None)
    try:
        response = client.post(f"{BASE}/install", headers=A)
    finally:
        app.dependency_overrides.pop(get_linear_app, None)

    assert response.status_code == 503
    assert response.json()["error_code"] == "LINEAR_UNAVAILABLE"


def test_install_requires_a_signed_in_tenant(api: TestClient) -> None:
    """Starting an install is a tenant route."""
    assert api.post(f"{BASE}/install").status_code == 401


def test_the_callback_forwards_the_code_unredeemed_to_the_dashboard(api: TestClient, linear: FakeLinear) -> None:
    """The code goes on to the dashboard in the fragment; nothing is exchanged without a session."""
    response = api.get(f"{BASE}/callback", params={"code": "abc", "state": "st"}, follow_redirects=False)

    assert response.status_code == 303
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{DASHBOARD}/integrations/linear/callback"
    assert location.query == ""
    assert parse_qs(location.fragment) == {"code": ["abc"], "state": ["st"]}
    assert linear.calls == []


def test_the_callback_forwards_a_declined_consent(api: TestClient) -> None:
    """A tenant declining in Linear lands back on the dashboard with the error."""
    response = api.get(f"{BASE}/callback", params={"error": "access_denied"}, follow_redirects=False)

    assert parse_qs(urlsplit(response.headers["location"]).fragment) == {"error": ["access_denied"]}


def test_completing_with_one_team_creates_an_enabled_sink_with_sealed_tokens(
    api: TestClient, linear: FakeLinear, table: Table
) -> None:
    """A single visible team is chosen for the tenant, and the tokens are sealed, never returned."""
    response = api.post(f"{BASE}/complete", json={"code": "abc", "state": _state()}, headers=A)

    assert response.status_code == 201
    body = response.json()
    assert "lin_access_SECRET" not in response.text
    sink = body["sink"]
    assert (sink["type"], sink["enabled"], sink["config"]["team_id"]) == ("linear", True, "team-1")
    assert sink["secrets_set"] == ["access_token", "refresh_token"]
    assert [team["key"] for team in body["teams"]] == ["ENG"]
    assert linear.calls[0][1]["grant_type"] == "authorization_code"
    assert linear.calls[0][1]["redirect_uri"] == REDIRECT
    assert linear.calls[1][2] == "Bearer lin_access_SECRET"
    stored = alert_sink_repository(get_settings()).find(ORG_A, sink["sink_id"])
    assert stored is not None
    opened = sink_sealer(get_settings()).open(
        "linear", org_id=ORG_A, sink_id=sink["sink_id"], field="access_token", sealed=stored.sealed["access_token"]
    )
    assert opened == "lin_access_SECRET"
    assert "lin_access_SECRET" not in str(table.scan()["Items"])


def test_completing_with_several_teams_waits_for_a_choice(api: TestClient, linear: FakeLinear) -> None:
    """With more than one team the sink is stored disabled and the teams are listed by key."""
    linear.answers = {"token": _tokens, "WatchlampTeams": _data(TWO_TEAMS)}

    response = api.post(f"{BASE}/complete", json={"code": "abc", "state": _state()}, headers=A)

    assert response.status_code == 201
    body = response.json()
    assert (body["sink"]["enabled"], body["sink"]["config"].get("team_id")) == (False, None)
    assert [team["key"] for team in body["teams"]] == ["ENG", "OPS"]
    teams = api.get(f"{BASE}/sinks/{body['sink']['sink_id']}/teams", headers=A)
    assert teams.status_code == 200
    assert [team["id"] for team in teams.json()["items"]] == ["team-1", "team-2"]


def test_a_state_signed_for_another_org_is_refused(api: TestClient, linear: FakeLinear) -> None:
    """A code captured from another org's install cannot be redeemed into this org."""
    response = api.post(f"{BASE}/complete", json={"code": "abc", "state": _state(ORG_B)}, headers=A)

    assert response.status_code == 400
    assert response.json()["error_code"] == "INVALID_STATE"
    assert linear.calls == []


def test_a_forged_state_is_refused(api: TestClient) -> None:
    """A state not signed with the deployment's key is refused."""
    forged = issue_install_state("not-the-key", ORG_A, NOW)

    response = api.post(f"{BASE}/complete", json={"code": "abc", "state": forged}, headers=A)

    assert response.json()["error_code"] == "INVALID_STATE"


def test_a_refused_code_is_a_client_error(api: TestClient, linear: FakeLinear) -> None:
    """A spent or expired code tells the tenant to start again."""
    linear.answers = {"token": lambda _form: httpx.Response(400, json={"error": "invalid_grant"})}

    response = api.post(f"{BASE}/complete", json={"code": "abc", "state": _state()}, headers=A)

    assert response.status_code == 400
    assert response.json()["error_code"] == "INVALID_CODE"


def test_a_linear_failure_listing_teams_stores_nothing(api: TestClient, linear: FakeLinear) -> None:
    """If the teams cannot be read the install is not half-saved."""
    linear.answers = {"token": _tokens, "WatchlampTeams": _error(503, "INTERNAL_SERVER_ERROR")}

    response = api.post(f"{BASE}/complete", json={"code": "abc", "state": _state()}, headers=A)

    assert response.status_code == 502
    assert api.get("/v1/alert-sinks", headers=A).json()["items"] == []


def test_teams_are_only_listed_for_the_callers_linear_sinks(api: TestClient) -> None:
    """Another org's sink, or a missing one, is not found."""
    created = api.post(f"{BASE}/complete", json={"code": "abc", "state": _state()}, headers=A).json()

    other = api.get(f"{BASE}/sinks/{created['sink']['sink_id']}/teams", headers=auth_headers(ORG_B))

    assert other.status_code == 404
