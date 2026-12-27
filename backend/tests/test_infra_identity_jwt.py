"""Every stage turns on gateway token verification against the issuer its identity function signs as."""

from __future__ import annotations

import re
from typing import Final

import pytest

from scripts.export_openapi import BACKEND_DIR

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
ENVIRONMENTS: Final = ("staging", "production")
TFVARS_STRING: Final = re.compile(r'^\s*(?P<name>[a-z_]+)\s*=\s*"(?P<value>[^"]*)"\s*$', re.MULTILINE)


def _tfvars(environment: str) -> dict[str, str]:
    """Read the string assignments of one environment's tfvars file.

    Args:
        environment: The environment name, which is also the file's stem under `infra/env/`.

    Returns:
        Each string variable the file assigns, keyed by variable name.
    """
    text = (INFRA_DIR / "env" / f"{environment}.tfvars").read_text(encoding="utf-8")
    return {match["name"]: match["value"] for match in TFVARS_STRING.finditer(text)}


def _expected_issuer(tfvars: dict[str, str]) -> str:
    """Derive the issuer the identity function signs as, the way `infra/route53.tf` builds its host.

    Args:
        tfvars: One environment's string assignments.

    Returns:
        The `https://api.<environment domain>/api/auth` issuer for that environment.
    """
    domain = tfvars["domain_name"]
    environment_domain = domain if tfvars["environment"] == "production" else f"staging.{domain}"
    return f"https://api.{environment_domain}/api/auth"


def _infra_source(name: str) -> str:
    """Read one Terraform file of the infra root module.

    Args:
        name: The file name under `infra/`.

    Returns:
        The file's text.
    """
    return (INFRA_DIR / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_each_stage_sets_the_issuer_its_identity_function_signs_as(environment: str) -> None:
    tfvars = _tfvars(environment)

    assert tfvars["environment"] == environment
    assert tfvars.get("identity_issuer") == _expected_issuer(tfvars)


def test_the_expected_issuer_matches_production_discovery() -> None:
    assert _expected_issuer({"environment": "production", "domain_name": "watchlamp.dev"}) == (
        "https://api.watchlamp.dev/api/auth"
    )
    assert _expected_issuer({"environment": "staging", "domain_name": "watchlamp.dev"}) == (
        "https://api.staging.watchlamp.dev/api/auth"
    )


def test_a_mismatched_issuer_fails_the_plan() -> None:
    outputs = _infra_source("outputs.tf")

    assert re.search(
        r"condition\s*=\s*var\.identity_issuer\s*==\s*null\s*\|\|\s*var\.identity_issuer\s*==\s*local\.identity_issuer",
        outputs,
    )


def test_the_native_authorizer_waits_for_the_identity_function() -> None:
    assert re.search(
        r"^\s*identity_jwt_depends_on\s*=\s*\[module\.api_lambda\.alias_arn,\s*module\.api_lambda\.version\]\s*$",
        _infra_source("apigateway.tf"),
        re.MULTILINE,
    )


def test_the_staging_gate_verifies_tokens_with_the_packaged_signing_keys() -> None:
    assert re.search(
        r"^\s*signing_public_keys\s*=\s*module\.identity\.signing_public_keys_pem\s*$",
        _infra_source("staging_access_gate.tf"),
        re.MULTILINE,
    )
