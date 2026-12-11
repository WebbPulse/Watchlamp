"""The alert sink routes: tenant CRUD, the save-time SSRF guard, and secrets kept sealed."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from app.domains.alerts.repository import alert_sink_repository
from app.domains.alerts.router import get_resolver
from app.settings import get_settings, reset_settings_cache
from tests.domains.alerts.fakes import PRIVATE_IP, PUBLIC_IP, WEBHOOK_HOST, WEBHOOK_SECRET, WEBHOOK_URL
from tests.domains.checks.fakes import FakeResolver
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.alerts.records import DeliveryKind, DeliveryStatus

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
SINKS = "/v1/alert-sinks"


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


@pytest.fixture
def api(client: TestClient, table: Table) -> Iterator[TestClient]:
    """Return the client over the mocked table, the webhook host resolving publicly.

    Args:
        client: The test client.
        table: The created single table.

    Yields:
        The client.
    """
    _ = table
    app: Any = client.app
    app.dependency_overrides[get_resolver] = lambda: FakeResolver(
        {WEBHOOK_HOST: [[PUBLIC_IP]], "internal.example.com": [[PRIVATE_IP]]}
    )
    yield client
    app.dependency_overrides.pop(get_resolver, None)


def _webhook(api: TestClient, headers: dict[str, str] = A, **overrides: object) -> dict[str, Any]:
    """Create a webhook sink and assert it succeeded.

    Args:
        api: The test client.
        headers: The caller.
        **overrides: Body fields to replace.

    Returns:
        The created sink.
    """
    body: dict[str, object] = {
        "name": "Pager relay",
        "type": "webhook",
        "config": {"url": WEBHOOK_URL, "secret": WEBHOOK_SECRET},
        **overrides,
    }
    response = api.post(SINKS, json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_a_webhook_is_saved_with_its_secrets_sealed(api: TestClient) -> None:
    """The response and the stored item carry neither the URL nor the signing secret."""
    created = _webhook(api)

    assert created["type"] == "webhook"
    assert created["enabled"] is True
    assert created["config"] == {}
    assert created["secrets_set"] == ["secret", "url"]
    listed = api.get(SINKS, headers=A)
    fetched = api.get(f"{SINKS}/{created['sink_id']}", headers=A)
    for text in (str(created), listed.text, fetched.text):
        assert "t0ps3cret" not in text
        assert WEBHOOK_SECRET not in text
    stored = alert_sink_repository(get_settings()).find(ORG_A, created["sink_id"])
    assert stored is not None
    assert set(stored.sealed) == {"secret", "url"}


def test_an_email_sink_keeps_its_recipients_public(api: TestClient) -> None:
    """Recipients are configuration, not secrets."""
    response = api.post(
        SINKS, json={"name": "On-call", "type": "email", "config": {"recipients": ["oncall@example.com"]}}, headers=A
    )

    assert response.status_code == 201
    assert response.json()["config"] == {"recipients": ["oncall@example.com"]}
    assert response.json()["secrets_set"] == []


@pytest.mark.parametrize(
    ("url", "error_code"),
    [
        ("https://10.0.0.1/hook", "INVALID_CONFIG"),
        ("http://hooks.example.com/hook", "INVALID_CONFIG"),
        ("https://internal.example.com/hook", "TARGET_REJECTED"),
        ("https://nowhere.example.com/hook", "TARGET_REJECTED"),
    ],
)
def test_unsafe_webhook_urls_are_refused_at_save(api: TestClient, url: str, error_code: str) -> None:
    """A private literal, plain HTTP, or a host that resolves privately or not at all is refused."""
    response = api.post(
        SINKS,
        json={"name": "x", "type": "webhook", "config": {"url": url, "secret": WEBHOOK_SECRET}},
        headers=A,
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == error_code
    assert WEBHOOK_SECRET not in response.text


def test_a_linear_sink_needs_an_access_token_but_not_a_refresh_token(api: TestClient) -> None:
    """The refresh token is optional; the access token is not, and neither is ever returned."""
    missing = api.post(SINKS, json={"name": "x", "type": "linear", "config": {"team_id": "t-1"}}, headers=A)
    created = api.post(
        SINKS,
        json={"name": "x", "type": "linear", "config": {"team_id": "t-1", "access_token": "lin_SECRET"}},
        headers=A,
    )

    assert missing.status_code == 422
    assert missing.json()["error_code"] == "INVALID_CONFIG"
    assert "access_token" in missing.json()["message"]
    assert created.status_code == 201
    assert created.json()["secrets_set"] == ["access_token"]
    assert "lin_SECRET" not in created.text


def test_a_standupless_sink_is_saved_with_its_key_sealed(api: TestClient) -> None:
    """The integration key is sealed at save and never returned."""
    key = "stup_ik_0123456789abcdefSECRET"
    response = api.post(
        SINKS, json={"name": "on-call", "type": "standupless", "config": {"integration_key": key}}, headers=A
    )

    assert response.status_code == 201
    created = response.json()
    assert (created["config"], created["secrets_set"]) == ({}, ["integration_key"])
    assert key not in response.text
    stored = alert_sink_repository(get_settings()).find(ORG_A, created["sink_id"])
    assert stored is not None
    assert set(stored.sealed) == {"integration_key"}


def test_a_standupless_sink_needs_its_key(api: TestClient) -> None:
    """A Standupless sink without an integration key is refused."""
    response = api.post(SINKS, json={"name": "x", "type": "standupless", "config": {}}, headers=A)

    assert response.status_code == 422
    assert response.json()["error_code"] == "INVALID_CONFIG"


def test_a_webhook_needs_both_secrets(api: TestClient) -> None:
    """A webhook without its signing secret is refused."""
    response = api.post(SINKS, json={"name": "x", "type": "webhook", "config": {"url": WEBHOOK_URL}}, headers=A)

    assert response.status_code == 422
    assert response.json()["error_code"] == "INVALID_CONFIG"


def test_patch_keeps_stored_secrets_and_reenabling_clears_the_reason(api: TestClient) -> None:
    """Renaming or re-enabling never needs the secrets resent; a stale version conflicts."""
    created = _webhook(api)
    sink_id = created["sink_id"]
    alert_sink_repository(get_settings()).disable(ORG_A, sink_id, "receiver answered 401")
    disabled = api.get(f"{SINKS}/{sink_id}", headers=A).json()
    assert disabled["enabled"] is False
    assert disabled["disabled_reason"] == "receiver answered 401"

    stale = api.patch(f"{SINKS}/{sink_id}", json={"name": "Renamed", "version": created["version"]}, headers=A)
    assert stale.status_code == 409
    assert stale.json()["error_code"] == "VERSION_CONFLICT"

    response = api.patch(
        f"{SINKS}/{sink_id}",
        json={"name": "Renamed", "enabled": True, "config": {}, "version": disabled["version"]},
        headers=A,
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert (updated["name"], updated["enabled"], updated["disabled_reason"]) == ("Renamed", True, None)
    assert updated["secrets_set"] == ["secret", "url"]


def test_patch_revets_a_new_url(api: TestClient) -> None:
    """Replacing the URL runs the SSRF guard again."""
    created = _webhook(api)

    response = api.patch(
        f"{SINKS}/{created['sink_id']}",
        json={"config": {"url": "https://internal.example.com/hook"}, "version": created["version"]},
        headers=A,
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "TARGET_REJECTED"


def test_another_org_cannot_see_or_change_a_sink(api: TestClient) -> None:
    """Every route is scoped to the caller's org."""
    created = _webhook(api)
    path = f"{SINKS}/{created['sink_id']}"

    assert api.get(path, headers=B).status_code == 404
    assert api.patch(path, json={"name": "x", "version": 1}, headers=B).status_code == 404
    assert api.delete(path, headers=B).status_code == 404
    assert api.get(SINKS, headers=B).json()["items"] == []
    assert api.delete(path, headers=A).status_code == 204
    assert api.get(path, headers=A).status_code == 404


def test_deliveries_are_listed_per_incident(api: TestClient) -> None:
    """Each sink's last outcome per change kind for an incident is readable by its org only."""
    repository = alert_sink_repository(get_settings())
    outcomes: tuple[tuple[DeliveryKind, DeliveryStatus], ...] = (("trigger", "delivered"), ("resolve", "retrying"))
    for kind, outcome in outcomes:
        repository.record_delivery(
            ORG_A,
            "inc-1",
            sink_id="s-1",
            sink_type="webhook",
            kind=kind,
            status=outcome,
            external_id=None,
            detail=None,
        )

    items = api.get("/v1/incidents/inc-1/deliveries", headers=A).json()["items"]

    assert sorted((item["sink_id"], item["kind"], item["status"]) for item in items) == [
        ("s-1", "resolve", "retrying"),
        ("s-1", "trigger", "delivered"),
    ]
    assert api.get("/v1/incidents/inc-1/deliveries", headers=B).json()["items"] == []
