"""The committed OpenAPI document matches the served routes, and the gateway routes match it."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Final

from scripts.export_openapi import BACKEND_DIR, SERVERS, TARGET, document, render

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi.testclient import TestClient

GATEWAY_ROUTES_FILE: Final = BACKEND_DIR.parent / "infra" / "apigateway.tf"
TENANT_PREFIX: Final = "/v1/"
ROUTE_KEY: Final = re.compile(r'^\s*"(GET|POST|PUT|PATCH|DELETE) (/[^"]*)"\s*=', re.MULTILINE)
TENANT_OPERATIONS: Final = {
    ("GET", "/v1/monitors"),
    ("POST", "/v1/monitors"),
    ("GET", "/v1/monitors/{monitor_id}"),
    ("PATCH", "/v1/monitors/{monitor_id}"),
    ("DELETE", "/v1/monitors/{monitor_id}"),
}
PROBE_OPERATIONS: Final = {("GET", "/health"), ("GET", "/")}
"""Gateway routes the shared health router serves outside the OpenAPI document."""


def _committed_operations() -> set[tuple[str, str]]:
    """Read every method and path pair the committed document declares.

    Returns:
        The upper-case method and path of each operation.
    """
    committed = json.loads(TARGET.read_text(encoding="utf-8"))
    return {(method.upper(), path) for path, operations in committed["paths"].items() for method in operations}


def _gateway_route_keys(source: Path) -> set[tuple[str, str]]:
    """Read the method and path of each explicit route key in a Terraform file.

    Args:
        source: The Terraform file declaring the routes.

    Returns:
        The method and path of each route key.
    """
    return {(method, path) for method, path in ROUTE_KEY.findall(source.read_text(encoding="utf-8"))}


def test_the_committed_openapi_document_is_up_to_date() -> None:
    """The committed openapi.json is byte for byte what the export script writes now."""
    assert TARGET.exists(), "openapi.json is missing: run uv run python scripts/export_openapi.py"
    assert TARGET.read_text(encoding="utf-8") == render(), (
        "openapi.json is stale: run uv run python scripts/export_openapi.py and commit the result"
    )


def test_the_document_names_the_published_servers() -> None:
    """The document carries the fixed servers block rather than one read from settings."""
    assert document()["servers"] == [dict(server) for server in SERVERS]


def test_the_document_carries_every_monitor_operation() -> None:
    """Every monitor operation the gateway routes is in the published document."""
    assert _committed_operations() >= TENANT_OPERATIONS


def test_every_tenant_operation_has_a_gateway_route() -> None:
    """Each `/v1` operation in the committed document has an explicit API Gateway route key.

    A router added to the app without a matching route would otherwise be answered with a
    gateway 404 only once deployed.
    """
    tenant_operations = {(method, path) for method, path in _committed_operations() if path.startswith(TENANT_PREFIX)}
    assert tenant_operations >= TENANT_OPERATIONS
    assert tenant_operations - _gateway_route_keys(GATEWAY_ROUTES_FILE) == set()


def test_every_gateway_route_is_an_operation_the_app_serves() -> None:
    """Each explicit API Gateway route key names a documented operation or a shared probe.

    A route renamed in the app without the gateway following would otherwise be refused
    with a gateway 404 only once deployed.
    """
    routes = _gateway_route_keys(GATEWAY_ROUTES_FILE)
    assert routes >= TENANT_OPERATIONS
    assert routes - _committed_operations() <= PROBE_OPERATIONS


def test_the_undocumented_gateway_probes_are_served(client: TestClient) -> None:
    """Each gateway probe left out of the document answers 200 from the app.

    Args:
        client: A test client over the whole surface.
    """
    for method, path in PROBE_OPERATIONS:
        assert client.request(method, path).status_code == 200, path


def test_the_route_key_reader_ignores_other_strings(tmp_path: Path) -> None:
    """Only quoted method-and-path map keys count as route keys.

    Args:
        tmp_path: A temporary directory for the sample Terraform file.
    """
    source = tmp_path / "routes.tf"
    source.write_text(
        'routes = {\n  "GET /health" = { integration = "api" }\n}\nname = "GET /not-a-key"\n',
        encoding="utf-8",
    )
    assert _gateway_route_keys(source) == {("GET", "/health")}
