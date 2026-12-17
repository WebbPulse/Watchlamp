"""The deployed API answers only on its custom domain, and nothing in infra still points at execute-api."""

from __future__ import annotations

import re
from typing import Final

from scripts.export_openapi import BACKEND_DIR

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
EXECUTE_API_REFERENCE: Final = re.compile(r"execute-api|module\.api\.api_endpoint")


def _infra_source(name: str) -> str:
    """Read one Terraform file of the infra root module.

    Args:
        name: The file name under `infra/`.

    Returns:
        The file's text.
    """
    return (INFRA_DIR / name).read_text(encoding="utf-8")


def test_the_execute_api_endpoint_is_disabled() -> None:
    assert re.search(r"^\s*disable_execute_api_endpoint\s*=\s*true\s*$", _infra_source("apigateway.tf"), re.MULTILINE)


def test_no_infra_file_points_at_the_execute_api_host() -> None:
    offenders = sorted(
        path.name for path in INFRA_DIR.glob("*.tf") if EXECUTE_API_REFERENCE.search(path.read_text(encoding="utf-8"))
    )

    assert offenders == []


def test_the_identity_issuer_lives_on_the_api_custom_domain() -> None:
    identity = _infra_source("identity.tf")

    assert re.search(r'^\s*identity_issuer\s*=\s*"\$\{local\.api_public_url\}/api/auth"\s*$', identity, re.MULTILINE)
    assert re.search(r"^\s*identity_registrable_domain\s*=\s*local\.environment_domain\s*$", identity, re.MULTILINE)
    alerts = _infra_source("alerts.tf")

    assert re.search(r'^\s*api_public_url\s*=\s*"https://\$\{local\.api_host\}"\s*$', alerts, re.MULTILINE)


def test_the_execute_api_reader_flags_an_endpoint_reference() -> None:
    assert EXECUTE_API_REFERENCE.search('host = trimprefix(module.api.api_endpoint, "https://")')
    assert EXECUTE_API_REFERENCE.search('connect_src = "https://*.execute-api.us-west-2.amazonaws.com"')
    assert not EXECUTE_API_REFERENCE.search('api_public_url = "https://${local.api_host}"')
