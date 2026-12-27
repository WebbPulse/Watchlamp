"""The `/v1/status-pages` API, exercised through HTTP against the mocked table."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from app.domains.monitors.repository import MonitorRepository, monitor_repository
from app.domains.statuspages.hosts import HostRouter, InMemoryHostRouteStore
from app.domains.statuspages.repository import StatusPageRepository, status_page_repository
from app.domains.statuspages.router import get_clock, get_host_router
from app.settings import get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.monitors.plans import Plan

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
STATUS_DOMAIN = "status.watchlamp.dev"


@pytest.fixture
def repository(table: Table, client: TestClient) -> Iterator[StatusPageRepository]:
    """Return the status page repository over the mocked table, with the clock pinned to T0.

    Args:
        table: The created single table.
        client: The test client whose clock is pinned.

    Yields:
        The repository.
    """
    _ = table
    app: Any = client.app
    app.dependency_overrides[get_clock] = lambda: T0
    yield status_page_repository(get_settings())
    app.dependency_overrides.pop(get_clock, None)


@pytest.fixture
def plans(repository: StatusPageRepository) -> MonitorRepository:
    """Return the repository that records each org's plan.

    Args:
        repository: Requested so the table exists.

    Returns:
        The monitor repository.
    """
    _ = repository
    return monitor_repository(get_settings())


def _body(**overrides: object) -> dict[str, Any]:
    """Build a valid create body, with any field overridden.

    Args:
        overrides: Fields to replace.

    Returns:
        The request body.
    """
    body: dict[str, Any] = {
        "slug": "acme",
        "title": "Acme status",
        "components": [
            {"monitor_id": "mon-api", "name": "API", "group": "Core"},
            {"monitor_id": "mon-web", "name": "Website"},
        ],
    }
    body.update(overrides)
    return body


def _create(client: TestClient, headers: dict[str, str] = A, **overrides: object) -> dict[str, Any]:
    """Create a page and assert it succeeded.

    Args:
        client: The test client.
        headers: The caller's credential.
        overrides: Body fields to replace.

    Returns:
        The created page's JSON.
    """
    response = client.post("/v1/status-pages", json=_body(**overrides), headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def _set_plan(plans: MonitorRepository, plan: Plan) -> None:
    """Put org A on a plan.

    Args:
        plans: The repository recording plans.
        plan: The plan.
    """
    plans.set_plan(ORG_A, plan)


def test_create_and_read_back(client: TestClient, repository: StatusPageRepository) -> None:
    """A created page reads back with its defaults and claims its slug."""
    created = _create(client)

    assert created["org_id"] == ORG_A
    assert created["version"] == 1
    assert created["theme"] == {"mode": "auto", "accent_color": "#2563eb"}
    assert created["custom_domain"] is None
    fetched = client.get(f"/v1/status-pages/{created['page_id']}", headers=A).json()
    assert fetched == created
    claim = repository.claim_for_slug("acme")
    assert claim is not None
    assert (claim.org_id, claim.page_id) == (ORG_A, created["page_id"])


def test_unbound_credential_is_refused(client: TestClient, repository: StatusPageRepository) -> None:
    """A credential bound to no org cannot create a page."""
    _ = repository
    response = client.post("/v1/status-pages", json=_body(), headers=auth_headers(None))

    assert response.status_code == 403


def test_other_orgs_page_reads_as_not_found(client: TestClient, repository: StatusPageRepository) -> None:
    """A page id from another org is not found on read, update or delete, and is not listed."""
    _ = repository
    created = _create(client)
    path = f"/v1/status-pages/{created['page_id']}"

    assert client.get(path, headers=B).status_code == 404
    assert client.patch(path, json={"version": 1, "title": "x"}, headers=B).status_code == 404
    assert client.delete(path, headers=B).status_code == 404
    assert client.get("/v1/status-pages", headers=B).json()["items"] == []


def test_list_pages_with_a_cursor(client: TestClient, repository: StatusPageRepository) -> None:
    """Listing pages walks the org's pages one page at a time."""
    _ = repository
    for index in range(3):
        _create(client, slug=f"page-{index}")

    first = client.get("/v1/status-pages", params={"limit": 2}, headers=A).json()
    second = client.get("/v1/status-pages", params={"limit": 2, "cursor": first["next_cursor"]}, headers=A).json()

    assert len(first["items"]) == 2
    assert (first["total"], first["total_is_lower_bound"]) == (3, False)
    assert len(second["items"]) == 1
    assert second["next_cursor"] is None
    assert second["total"] is None
    assert client.get("/v1/status-pages", params={"cursor": "junk"}, headers=A).status_code == 400


def test_slug_is_unique_across_orgs(client: TestClient, repository: StatusPageRepository) -> None:
    """A slug another org holds is refused with SLUG_TAKEN."""
    _ = repository
    _create(client)
    response = client.post("/v1/status-pages", json=_body(), headers=B)

    assert response.status_code == 409
    assert response.json()["error_code"] == "SLUG_TAKEN"


@pytest.mark.parametrize("slug", ["ab", "-acme", "acme-", "Acme Status", "a" * 64, "acme.io"])
def test_invalid_slug_is_refused(client: TestClient, repository: StatusPageRepository, slug: str) -> None:
    """A slug that is not a single DNS label of 3 to 63 characters is refused."""
    _ = repository
    response = client.post("/v1/status-pages", json=_body(slug=slug), headers=A)

    assert response.status_code == 422


def test_repeated_monitor_is_refused(client: TestClient, repository: StatusPageRepository) -> None:
    """A page may show each monitor once."""
    _ = repository
    components = [{"monitor_id": "m", "name": "One"}, {"monitor_id": "m", "name": "Two"}]

    assert client.post("/v1/status-pages", json=_body(components=components), headers=A).status_code == 422


def test_free_plan_cannot_attach_a_custom_domain(client: TestClient, repository: StatusPageRepository) -> None:
    """Free is refused a custom domain on create and on update, with the plan-limit code."""
    _ = repository
    refused = client.post("/v1/status-pages", json=_body(custom_domain="status.acme.com"), headers=A)
    created = _create(client)
    patched = client.patch(
        f"/v1/status-pages/{created['page_id']}", json={"version": 1, "custom_domain": "status.acme.com"}, headers=A
    )

    assert refused.status_code == 403
    assert refused.json()["error_code"] == "PLAN_LIMIT_EXCEEDED"
    assert patched.status_code == 403
    assert patched.json()["error_code"] == "PLAN_LIMIT_EXCEEDED"


@pytest.mark.parametrize("plan", ["starter", "team", "business"])
def test_paid_plans_attach_a_custom_domain(
    client: TestClient, repository: StatusPageRepository, plans: MonitorRepository, plan: Plan
) -> None:
    """Every paid plan attaches a custom domain, normalized, and claims it."""
    _set_plan(plans, plan)
    created = _create(client, custom_domain="Status.Acme.com.")

    assert created["custom_domain"] == "status.acme.com"
    claim = repository.claim_for_domain("status.acme.com")
    assert claim is not None
    assert claim.page_id == created["page_id"]


def test_custom_domain_is_unique(
    client: TestClient, repository: StatusPageRepository, plans: MonitorRepository
) -> None:
    """A domain another page holds is refused with DOMAIN_TAKEN."""
    _ = repository
    _set_plan(plans, "team")
    _create(client, custom_domain="status.acme.com")
    response = client.post("/v1/status-pages", json=_body(slug="other", custom_domain="status.acme.com"), headers=A)

    assert response.status_code == 409
    assert response.json()["error_code"] == "DOMAIN_TAKEN"


@pytest.mark.parametrize("domain", ["localhost", "acme", "status..acme.com", "-x.acme.com", "acme.123", "a b.com"])
def test_invalid_custom_domain_is_refused(
    client: TestClient, repository: StatusPageRepository, plans: MonitorRepository, domain: str
) -> None:
    """Anything that is not a fully qualified hostname is refused."""
    _ = repository
    _set_plan(plans, "team")

    assert client.post("/v1/status-pages", json=_body(custom_domain=domain), headers=A).status_code == 422


def test_downgraded_org_can_remove_its_custom_domain(
    client: TestClient, repository: StatusPageRepository, plans: MonitorRepository
) -> None:
    """Clearing a domain is allowed on Free and releases the claim."""
    _set_plan(plans, "starter")
    created = _create(client, custom_domain="status.acme.com")
    _set_plan(plans, "free")

    response = client.patch(
        f"/v1/status-pages/{created['page_id']}", json={"version": 1, "custom_domain": None}, headers=A
    )

    assert response.status_code == 200, response.text
    assert response.json()["custom_domain"] is None
    assert repository.claim_for_domain("status.acme.com") is None


def test_update_keeps_an_unnamed_custom_domain(
    client: TestClient, repository: StatusPageRepository, plans: MonitorRepository
) -> None:
    """A PATCH that does not name custom_domain keeps it, even after a downgrade."""
    _set_plan(plans, "starter")
    created = _create(client, custom_domain="status.acme.com")
    _set_plan(plans, "free")

    response = client.patch(f"/v1/status-pages/{created['page_id']}", json={"version": 1, "title": "New"}, headers=A)

    assert response.status_code == 200, response.text
    assert response.json()["custom_domain"] == "status.acme.com"
    assert repository.claim_for_domain("status.acme.com") is not None


def test_update_moves_the_slug_claim(client: TestClient, repository: StatusPageRepository) -> None:
    """Renaming the slug releases the old claim, so another page can take it."""
    created = _create(client)
    response = client.patch(
        f"/v1/status-pages/{created['page_id']}",
        json={"version": 1, "slug": "acme-2", "theme": {"mode": "dark", "accent_color": "#FF0000"}},
        headers=A,
    )

    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2
    assert response.json()["theme"] == {"mode": "dark", "accent_color": "#ff0000"}
    assert repository.claim_for_slug("acme") is None
    assert repository.claim_for_slug("acme-2") is not None
    _create(client, headers=B)


def test_update_to_a_taken_slug_is_refused(client: TestClient, repository: StatusPageRepository) -> None:
    """Renaming to a slug another page holds is refused and changes nothing."""
    _ = repository
    _create(client, slug="taken")
    created = _create(client)
    path = f"/v1/status-pages/{created['page_id']}"

    response = client.patch(path, json={"version": 1, "slug": "taken"}, headers=A)

    assert response.status_code == 409
    assert response.json()["error_code"] == "SLUG_TAKEN"
    assert client.get(path, headers=A).json()["slug"] == "acme"


def test_stale_version_is_refused(client: TestClient, repository: StatusPageRepository) -> None:
    """A change based on an old version is a conflict."""
    _ = repository
    created = _create(client)
    path = f"/v1/status-pages/{created['page_id']}"
    assert client.patch(path, json={"version": 1, "title": "One"}, headers=A).status_code == 200

    response = client.patch(path, json={"version": 1, "title": "Two"}, headers=A)

    assert response.status_code == 409
    assert response.json()["error_code"] == "VERSION_CONFLICT"


def test_update_replaces_components(client: TestClient, repository: StatusPageRepository) -> None:
    """A new component list replaces the old one."""
    _ = repository
    created = _create(client)
    components = [{"monitor_id": "mon-db", "name": "Database", "group": "Core"}]

    response = client.patch(
        f"/v1/status-pages/{created['page_id']}", json={"version": 1, "components": components}, headers=A
    )

    assert response.json()["components"] == components


def test_delete_releases_every_claim(
    client: TestClient, repository: StatusPageRepository, plans: MonitorRepository
) -> None:
    """Deleting a page removes it and frees its slug and domain."""
    _set_plan(plans, "team")
    created = _create(client, custom_domain="status.acme.com")
    path = f"/v1/status-pages/{created['page_id']}"

    assert client.delete(path, headers=A).status_code == 204
    assert client.get(path, headers=A).status_code == 404
    assert repository.claim_for_slug("acme") is None
    assert repository.claim_for_domain("status.acme.com") is None
    assert client.delete(path, headers=A).status_code == 404


@pytest.fixture
def routes(client: TestClient, repository: StatusPageRepository) -> Iterator[InMemoryHostRouteStore]:
    """Route hostnames into memory under a pinned status domain.

    Args:
        client: The test client whose host router is replaced.
        repository: Requested so the table exists.

    Yields:
        The route store the API writes to.
    """
    _ = repository
    store = InMemoryHostRouteStore()
    app: Any = client.app
    app.dependency_overrides[get_host_router] = lambda: HostRouter(status_domain=STATUS_DOMAIN, store=store)
    yield store
    app.dependency_overrides.pop(get_host_router, None)


def test_hostnames_route_to_the_page(
    client: TestClient, plans: MonitorRepository, routes: InMemoryHostRouteStore
) -> None:
    """Creating a page routes its slug host and its custom domain to it."""
    _set_plan(plans, "team")
    created = _create(client, custom_domain="status.acme.com")

    assert routes.routes == {
        f"acme.{STATUS_DOMAIN}": created["page_id"],
        "status.acme.com": created["page_id"],
    }


def test_changing_hostnames_reroutes_the_page(
    client: TestClient, plans: MonitorRepository, routes: InMemoryHostRouteStore
) -> None:
    """A new slug and a removed custom domain drop their old routes."""
    _set_plan(plans, "team")
    created = _create(client, custom_domain="status.acme.com")
    response = client.patch(
        f"/v1/status-pages/{created['page_id']}",
        json={"version": 1, "slug": "acme-co", "custom_domain": None},
        headers=A,
    )

    assert response.status_code == 200, response.text
    assert routes.routes == {f"acme-co.{STATUS_DOMAIN}": created["page_id"]}


def test_deleting_a_page_drops_its_routes(
    client: TestClient, plans: MonitorRepository, routes: InMemoryHostRouteStore
) -> None:
    """A deleted page leaves no hostname routing to it."""
    _set_plan(plans, "team")
    created = _create(client, custom_domain="status.acme.com")

    assert client.delete(f"/v1/status-pages/{created['page_id']}", headers=A).status_code == 204
    assert routes.routes == {}


def test_refused_write_routes_nothing(client: TestClient, routes: InMemoryHostRouteStore) -> None:
    """A write the table refuses leaves the routes as they were."""
    first = _create(client)
    taken = client.post("/v1/status-pages", json=_body(), headers=B)

    assert taken.status_code == 409
    assert routes.routes == {f"acme.{STATUS_DOMAIN}": first["page_id"]}


@pytest.mark.parametrize("domain", [STATUS_DOMAIN, f"other.{STATUS_DOMAIN}", f"a.b.{STATUS_DOMAIN}"])
def test_custom_domain_under_the_status_domain_is_refused(
    client: TestClient, plans: MonitorRepository, routes: InMemoryHostRouteStore, domain: str
) -> None:
    """No plan may claim a custom domain the status domain wildcard already serves."""
    _set_plan(plans, "business")
    refused = client.post("/v1/status-pages", json=_body(custom_domain=domain), headers=A)
    created = _create(client)
    patched = client.patch(
        f"/v1/status-pages/{created['page_id']}", json={"version": 1, "custom_domain": domain}, headers=A
    )

    assert refused.status_code == 422
    assert refused.json()["error_code"] == "RESERVED_DOMAIN"
    assert patched.status_code == 422
    assert patched.json()["error_code"] == "RESERVED_DOMAIN"
    assert domain not in routes.routes
