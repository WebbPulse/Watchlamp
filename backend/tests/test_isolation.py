"""Cross-tenant isolation: every route, called as one org on another org's resources, is refused and leaks nothing.

The shared kit in `webbpulse.e2e.isolation` walks every route the application registers, so a
route added later is covered with no change here. Watchlamp takes the org from the verified
credential, never from the path, so no route carries a tenant path parameter: each probe sends
the owner's resource ids as the intruder, which must answer 403 or 404 and name nothing of the
owner's. The seeding hook creates a monitor, a status page, an incident, a maintenance window,
an alert sink, an invite and an API key in an org through the API.
"""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from webbpulse.e2e.isolation import (
    IsolationCase,
    IsolationOrg,
    IsolationReport,
    IsolationSeed,
    IsolationSeeding,
    ProbeResponse,
    Requester,
    Tenant,
    assert_isolated,
    isolation_exempt,
)
from webbpulse.identity import create_identity_tables
from webbpulse.identity.users import DynamoUsersRepository
from webbpulse.tenancy.core import Org, OrgId

from app.domains.alerts.router import get_resolver
from app.domains.identity.users import WatchlampUser
from app.domains.incidents.dispatch import InMemoryDispatcher
from app.domains.incidents.events import IncidentEvents
from app.domains.incidents.router import get_dispatcher, get_events
from app.domains.monitors.repository import monitor_repository
from app.domains.monitors.router import get_shard_membership
from app.domains.orgs.router import get_sender
from app.events import InMemoryEventPublisher
from app.settings import get_settings, reset_settings_cache
from app.wiring import build_app
from tests.domains.alerts.fakes import PUBLIC_IP, WEBHOOK_HOST, WEBHOOK_SECRET, WEBHOOK_URL, FakeEmailSender
from tests.domains.checks.fakes import FakeResolver
from tests.domains.monitors.conftest import MASTER_KEY, RecordingShards, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from fastapi import FastAPI
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table
    from starlette.routing import BaseRoute

pytest_plugins = ["webbpulse.e2e.isolation"]

ORG_IDS: Final = ("01JB0000000000000000000AAA", "01JB0000000000000000000BBB")
"""The two orgs the kit runs as, in canonical ULID form."""

OWNER_IDS: Final = ("isolation-owner-a", "isolation-owner-b")
"""The account owning each org, in the same order."""

CONFIRMATION_PATH: Final = "/v1/email-confirmations"
"""The email recipient confirmation page and its post, which reads no credential at all."""

CONFIRMATION_REASON: Final = (
    "The signed token in the body is the only credential and names a recipient, not an org; "
    "tests/domains/alerts/test_email_confirmation_routes.py test_a_bad_link_confirms_nothing "
    "proves a forged or foreign token confirms nothing."
)
"""Why the confirmation link leaves the walk."""

SESSION_PATH: Final = "/api/auth/sessions/{family_id}"
"""The identity issuer's session revocation, keyed by the signed in user rather than an org."""

CREDENTIAL_DENIED: Final = frozenset({HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND})
"""What an org credential gets from an identity route that answers only to the issuer's own session.

The route is the shared `webbpulse.identity` issuer's, keyed by the signed in user and its
session family rather than by an org, so a gateway org credential carries no session and is
refused with 401 before any lookup. The family id is a placeholder per org for that reason.
"""

DELIVERIES_PATH: Final = "/v1/incidents/{incident_id}/deliveries"
"""The delivery records of one incident, read under the caller's own org key."""

DELIVERIES_DENIED: Final = frozenset({HTTPStatus.OK, HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND})
"""What a foreign caller may get from the delivery list: its own org's records, always empty.

The records live under the caller's org and the incident id, so a foreign or unknown incident
answers the same empty list and nothing tells the two apart; the kit still fails the probe if
the body names anything of the owner's.
"""


def _mark(route: BaseRoute, reason: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exempt one route for this test only, since routers are shared module state.

    Args:
        route: The route.
        reason: Why the route leaves the walk.
        monkeypatch: Undoes the change after the test.
    """
    extra = getattr(route, "openapi_extra", None)
    current = dict(extra) if isinstance(extra, dict) else {}
    monkeypatch.setattr(route, "openapi_extra", {**current, **isolation_exempt(reason)})


@pytest.fixture
def isolation_app(
    aws_credentials: None, table: Table, dynamodb_resource: DynamoDBServiceResource, monkeypatch: pytest.MonkeyPatch
) -> Iterator[FastAPI]:
    """Every domain over the mocked table, with outbound calls replaced by in-memory fakes.

    Args:
        aws_credentials: The package fixture that sets fake credentials and mocks AWS.
        table: The created single table.
        dynamodb_resource: The mocked DynamoDB resource the identity tables are created in.
        monkeypatch: Sets the envelope key and marks the exempt routes.

    Yields:
        The application.
    """
    _ = (aws_credentials, table)
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    monkeypatch.setenv("ALERT_EMAIL_FROM", "alerts@watchlamp.dev")
    monkeypatch.setenv("DASHBOARD_URL", "https://app.watchlamp.dev")
    reset_settings_cache()
    settings = get_settings()
    create_identity_tables(dynamodb_resource.meta.client, settings.dynamodb_table_prefix)
    users = DynamoUsersRepository(model=WatchlampUser, prefix=settings.dynamodb_table_prefix)
    for org_id, owner_id in zip(ORG_IDS, OWNER_IDS, strict=True):
        users.create(WatchlampUser(id=owner_id, email=f"{owner_id}@acme.dev", org_id=org_id))
        monitor_repository(settings).set_plan(org_id, "team")
    app = build_app()
    with TestClient(app):
        shards = RecordingShards()
        dispatcher = InMemoryDispatcher()
        events = IncidentEvents(InMemoryEventPublisher())
        resolver = FakeResolver({WEBHOOK_HOST: [[PUBLIC_IP]]})
        sender = FakeEmailSender()
        app.dependency_overrides[get_sender] = lambda: sender
        app.dependency_overrides[get_shard_membership] = lambda: shards
        app.dependency_overrides[get_resolver] = lambda: resolver
        app.dependency_overrides[get_dispatcher] = lambda: dispatcher
        app.dependency_overrides[get_events] = lambda: events
        for context in iter_route_contexts(app.routes):
            if context.path == CONFIRMATION_PATH:
                _mark(context.original_route, CONFIRMATION_REASON, monkeypatch)
        yield app
    reset_settings_cache()


@pytest.fixture
def isolation_orgs() -> tuple[IsolationOrg, ...]:
    """Two orgs, each owned by its own user, with each org's name as its marker.

    Watchlamp keeps no org directory: an org is the tenant its credential is bound to.

    Returns:
        The orgs.
    """
    orgs: list[IsolationOrg] = []
    for index, org_id in enumerate(ORG_IDS):
        org = Org(
            org_id=OrgId(org_id),
            slug=f"isolation-{'ab'[index]}",
            name=f"Isolation org {'AB'[index]}",
            status="active",
            created_at=datetime.now(UTC),
        )
        orgs.append(IsolationOrg(org=org, owner_user_id=OWNER_IDS[index], markers=(org.name,)))
    return tuple(orgs)


@pytest.fixture
def isolation_requester(isolation_app: FastAPI) -> Iterator[Callable[[IsolationOrg], Requester]]:
    """Build a client carrying the gateway claims of an org's owner.

    Args:
        isolation_app: The application under test.

    Yields:
        A function from an isolation org to its owner's client.
    """
    clients: list[TestClient] = []

    def build(org: IsolationOrg) -> Requester:
        """Build the owner's client.

        Args:
            org: The org.

        Returns:
            The client.
        """
        client = TestClient(
            isolation_app,
            headers=auth_headers(org.org.org_id, subject=org.owner_user_id),
            raise_server_exceptions=False,
        )
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.close()


def _created(response: ProbeResponse) -> dict[str, object]:
    """Fail unless a seeding request created its resource, and answer what it made.

    Args:
        response: The response.

    Returns:
        The decoded body.
    """
    assert response.status_code == HTTPStatus.CREATED, response.text
    body = json.loads(response.text)
    assert isinstance(body, dict)
    return body


def _id(body: dict[str, object], name: str) -> str:
    """Read one id field from a created resource.

    Args:
        body: The decoded body.
        name: The field.

    Returns:
        The id.
    """
    value = body[name]
    assert isinstance(value, str)
    return value


def _seed(tenant: Tenant) -> IsolationSeeding:
    """Create one of each tenant resource in an org through its owner's client.

    Args:
        tenant: The org and its owner's client.

    Returns:
        The path parameters naming the resources.
    """
    owner = tenant.requester
    suffix = secrets.token_hex(4)
    monitor = _created(
        owner.request(
            "POST",
            "/v1/monitors",
            json={"name": f"Homepage {suffix}", "check": {"url": f"https://{suffix}.example.com/health"}},
        )
    )
    monitor_id = _id(monitor, "monitor_id")
    page = _created(
        owner.request(
            "POST",
            "/v1/status-pages",
            json={
                "slug": f"status-{suffix}",
                "title": f"Status {suffix}",
                "components": [{"monitor_id": monitor_id, "name": "API"}],
            },
        )
    )
    incident = _created(
        owner.request(
            "POST",
            "/v1/incidents",
            json={"title": f"Errors {suffix}", "body": "Investigating.", "components": [monitor_id]},
        )
    )
    opens = datetime.now(UTC) + timedelta(hours=1)
    window = _created(
        owner.request(
            "POST",
            "/v1/maintenance",
            json={
                "title": f"Upgrade {suffix}",
                "starts_at": opens.isoformat(),
                "ends_at": (opens + timedelta(hours=1)).isoformat(),
                "components": [monitor_id],
            },
        )
    )
    sink = _created(
        owner.request(
            "POST",
            "/v1/alert-sinks",
            json={
                "name": f"Relay {suffix}",
                "type": "webhook",
                "config": {"url": WEBHOOK_URL, "secret": WEBHOOK_SECRET},
            },
        )
    )
    invite = _created(owner.request("POST", "/v1/org/invites", json={"email": f"{suffix}@acme.dev"}))
    key = _created(owner.request("POST", "/v1/api-keys", json={"name": f"CI {suffix}", "scopes": ["read"]}))
    incident_body = incident.get("incident")
    incident_id = _id(incident_body, "incident_id") if isinstance(incident_body, dict) else _id(incident, "incident_id")
    params = {
        "monitor_id": monitor_id,
        "page_id": _id(page, "page_id"),
        "incident_id": incident_id,
        "maintenance_id": _id(window, "maintenance_id"),
        "sink_id": _id(sink, "sink_id"),
        "user_id": tenant.owner_user_id,
        "invite_id": _id(invite, "invite_id"),
        "key_id": _id(key, "key_id"),
        "family_id": f"family-{suffix}",
    }
    return IsolationSeeding(params=params)


@pytest.fixture
def isolation_seed() -> IsolationSeed:
    """Seed one of each tenant resource in an org, each with an id unique to it.

    Returns:
        The seeding hook.
    """
    return _seed


@pytest.fixture
def isolation_overrides() -> tuple[IsolationCase, ...]:
    """Cases for the two routes whose refusal is not a 403 or 404.

    Returns:
        The cases: the issuer's 401 on session revocation, and the org-keyed delivery list's
        empty 200.
    """
    return (
        IsolationCase(method="DELETE", path=SESSION_PATH, denied=frozenset(map(int, CREDENTIAL_DENIED))),
        IsolationCase(method="GET", path=DELIVERIES_PATH, denied=frozenset(map(int, DELIVERIES_DENIED))),
    )


def test_no_route_reaches_another_orgs_resources(isolation_report: IsolationReport) -> None:
    """Every route, as every org on every other org's resources, answers 403 or 404 and leaks nothing.

    Args:
        isolation_report: The kit's findings over the whole application.
    """
    assert_isolated(isolation_report)
