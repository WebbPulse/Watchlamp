"""Each operation declares auth exactly when the gateway puts the identity authorizer on it."""

from __future__ import annotations

import re
from typing import Final

from webbpulse.e2e.gateway import operations_from_openapi

from e2e.conftest import e2e_openapi_document
from scripts.export_openapi import BACKEND_DIR

GATEWAY_ROUTES_FILE: Final = BACKEND_DIR.parent / "infra" / "apigateway.tf"
TENANT_ROUTE_KEY: Final = re.compile(
    r'^\s*"(GET|POST|PUT|PATCH|DELETE) (/[^"]*)"\s*=\s*local\.tenant_route\s*$', re.MULTILINE
)
ANONYMOUS_OPERATIONS: Final = {
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/refresh"),
    ("POST", "/api/auth/reset"),
    ("POST", "/api/auth/reset/confirm"),
    ("POST", "/api/auth/verify-email"),
    ("POST", "/api/auth/verify-email/confirm"),
    ("GET", "/v1/email-confirmations"),
    ("POST", "/v1/email-confirmations"),
    ("GET", "/v1/email-unsubscribes"),
    ("POST", "/v1/email-unsubscribes"),
    ("GET", "/v1/email-unsubscribes/one-click"),
    ("POST", "/v1/email-unsubscribes/one-click"),
    ("GET", "/v1/integrations/linear/callback"),
}
"""Operations a caller reaches without a token, which must keep declaring no security."""


def _identity_authorized_route_keys() -> set[tuple[str, str]]:
    """Read the route keys the gateway serves through the identity authorizer.

    Returns:
        The method and path of each route key mapped to `local.tenant_route`.
    """
    source = GATEWAY_ROUTES_FILE.read_text(encoding="utf-8")
    return {(method, path) for method, path in TENANT_ROUTE_KEY.findall(source)}


def _declared_auth() -> dict[tuple[str, str], bool]:
    """Read whether each operation of the e2e document requires auth, as the e2e suite does.

    Returns:
        Each operation's method and path, mapped to its `requires_auth` reading.
    """
    return {
        (operation.method, operation.path): operation.requires_auth
        for operation in operations_from_openapi(e2e_openapi_document())
    }


def test_the_gateway_routes_tenant_operations_through_the_identity_authorizer() -> None:
    """The route key reader finds the tenant routes, so the checks below are not vacuous."""
    keys = _identity_authorized_route_keys()
    assert ("GET", "/v1/alert-sinks") in keys
    assert ("GET", "/v1/monitors") in keys
    assert ("GET", "/v1/integrations/linear/callback") not in keys


def test_every_identity_authorized_operation_declares_auth() -> None:
    """Each operation behind the identity authorizer carries a security requirement."""
    declared = _declared_auth()
    missing = {key for key in _identity_authorized_route_keys() if not declared.get(key, False)}
    assert missing == set()


def test_only_identity_authorized_operations_declare_auth() -> None:
    """No operation outside the identity authorizer claims a security requirement.

    An operation declaring auth on a route with no authorizer would be served with no claims.
    """
    secured = {key for key, requires_auth in _declared_auth().items() if requires_auth}
    assert secured == _identity_authorized_route_keys()


def test_the_anonymous_operations_declare_no_auth() -> None:
    """Sign-in, email confirmation and the Linear callback stay open to anonymous callers."""
    declared = _declared_auth()
    assert declared.keys() >= ANONYMOUS_OPERATIONS
    assert {key for key in ANONYMOUS_OPERATIONS if declared[key]} == set()
