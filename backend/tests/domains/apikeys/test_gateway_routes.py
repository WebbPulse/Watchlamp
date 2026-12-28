"""The gateway lets API keys through on tenant routes, and on no route that needs a person."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from webbpulse.e2e.gateway import operations_from_openapi
from webbpulse.identity.api_keys import API_KEY_PREFIX, is_api_key
from webbpulse.testing import make_request_context_headers

from app.tenancy import PERSON_REQUIRED
from e2e.conftest import e2e_openapi_document
from scripts.export_openapi import BACKEND_DIR
from tests.domains.monitors.conftest import auth_headers

if TYPE_CHECKING:
    from tests.domains.orgs.conftest import OrgWorld

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
NO_SUCH_ID: Final = "nothing"


def _source(name: str) -> str:
    """Read one Terraform file of the infra root module, with runs of spaces collapsed.

    Args:
        name: The file name under `infra/`.

    Returns:
        The file's text.
    """
    return re.sub(r" +", " ", (INFRA_DIR / name).read_text(encoding="utf-8"))


def _person_route_pattern() -> re.Pattern[str]:
    """Read the pattern that keeps a route key on the authorizer that admits people only.

    Returns:
        The compiled pattern.
    """
    match = re.search(r'^ person_route_pattern = "(.+)"$', _source("apigateway.tf"), re.MULTILINE)
    assert match, "apigateway.tf names no person_route_pattern"
    return re.compile(match.group(1))


def _key(world: OrgWorld) -> str:
    """Create a key that may read and write.

    Args:
        world: The API.

    Returns:
        The plaintext key.
    """
    headers = auth_headers(world.org_of("ada"), subject="ada")
    created = world.client.post("/v1/api-keys", json={"name": "CI", "scopes": ["read", "write"]}, headers=headers)
    assert created.status_code == 201, created.text
    return str(created.json()["secret"])


def test_the_routes_that_need_a_person_are_exactly_those_the_gateway_keeps_from_keys(world: OrgWorld) -> None:
    pattern = _person_route_pattern()
    admitted = make_request_context_headers(extra={"authorizer": {"lambda": {"auth_source": "api_key"}}})
    headers = {**admitted, "Authorization": f"Bearer {_key(world)}"}
    kept_from_keys: set[str] = set()
    refused: set[str] = set()

    for operation in operations_from_openapi(e2e_openapi_document()):
        if not operation.requires_auth:
            continue
        key = f"{operation.method} {operation.path}"
        if pattern.search(key):
            kept_from_keys.add(key)
        path = re.sub(r"\{[^}]+\}", NO_SUCH_ID, operation.path)
        response = world.client.request(operation.method, path, headers=headers)
        if response.status_code == 403 and response.json()["error_code"] == PERSON_REQUIRED:
            refused.add(key)

    assert refused
    assert kept_from_keys == refused


def test_the_kept_routes_drop_the_authorizer_that_admits_keys() -> None:
    gateway = _source("apigateway.tf")

    assert (
        "}, local.e2e_target_routes) : key => "
        "merge(route, can(regex(local.person_route_pattern, key)) ? { authorizer = null } : {}) }"
    ) in gateway
    assert (
        'tenant_route = { integration = "api", require_identity_jwt = true, authorizer = local.api_key_authorizer }'
    ) in gateway


def test_the_gateway_admits_the_prefix_the_key_store_mints_and_no_other(world: OrgWorld) -> None:
    secret = _key(world)

    assert is_api_key(secret)
    assert secret.startswith(API_KEY_PREFIX)
    assert f'\n api_key_prefixes = ["{API_KEY_PREFIX}"]\n' in _source("apigateway.tf")


def test_both_stages_admit_that_prefix() -> None:
    admitted = "\n api_key_prefixes = local.api_key_prefixes\n"

    assert admitted in _source("apigateway.tf")
    assert admitted in _source("staging_access_gate.tf")


def test_the_gateway_never_reuses_an_answer_about_a_key() -> None:
    gateway = _source("apigateway.tf")

    assert re.findall(r"result_ttl_seconds = (\d+)", gateway) == ["0"]
    assert 'identity_sources = ["$request.header.Authorization"]' in gateway
