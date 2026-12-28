"""Only the staging gateway routes the switchable e2e target, and only its read is anonymous."""

from __future__ import annotations

import re
from typing import Final

from app.domains.e2e_target.router import TARGET_PATH
from app.wiring import E2E_TARGET_ENVIRONMENT
from scripts.export_openapi import BACKEND_DIR

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
ROUTE_LINE: Final = re.compile(r'^\s*"(?P<key>[A-Z]+ /[^"]*)"\s*=\s*(?P<value>.+?)\s*$', re.MULTILINE)


def _source(name: str) -> str:
    """Read one Terraform file of the infra root module.

    Args:
        name: The file name under `infra/`.

    Returns:
        The file's text.
    """
    return (INFRA_DIR / name).read_text(encoding="utf-8")


def test_only_the_read_is_anonymous() -> None:
    routes = {match["key"]: match["value"] for match in ROUTE_LINE.finditer(_source("e2e_target.tf"))}

    assert routes == {
        f"GET {TARGET_PATH}": '{ integration = "api", authorization_type = "NONE" }',
        f"PUT {TARGET_PATH}": "local.tenant_route",
        f"DELETE {TARGET_PATH}": "local.tenant_route",
    }


def test_the_route_keys_exist_in_the_environment_that_serves_them_alone() -> None:
    assert f'if var.environment == "{E2E_TARGET_ENVIRONMENT}"' in _source("e2e_target.tf")


def test_the_gateway_takes_the_target_from_the_gated_map_alone() -> None:
    gateway = _source("apigateway.tf")

    assert "}, local.e2e_target_routes)" in gateway
    assert "/e2e/" not in gateway
