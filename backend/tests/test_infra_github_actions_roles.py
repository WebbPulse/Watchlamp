"""The GitHub Actions roles take their shared grants from the platform module presets, not hand-written copies."""

from __future__ import annotations

import re
from typing import Final

from scripts.export_openapi import BACKEND_DIR

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
ARTIFACTS_ACCOUNT_ID: Final = "432410731887"
HAND_WRITTEN_PRESET_SIDS: Final = (
    "CodeArtifactToken",
    "CodeArtifactRead",
    "CodeArtifactBearerToken",
    "LambdaArtifactList",
    "LambdaArtifactReadWrite",
    "E2EReadGatewayRoutes",
    "E2EReadAccessLog",
)


def _infra_source(name: str) -> str:
    """Read one Terraform file of the infra root module.

    Args:
        name: The file name under `infra/`.

    Returns:
        The file's text.
    """
    return (INFRA_DIR / name).read_text(encoding="utf-8")


def _module_block(source: str, name: str) -> str:
    """Cut one top-level module block out of a Terraform file.

    Args:
        source: The Terraform file's text.
        name: The module's label.

    Returns:
        The block's text, from its `module` line to its closing brace.

    Raises:
        AssertionError: The file has no module block with that label.
    """
    match = re.search(rf'^module "{re.escape(name)}" \{{\n.*?^\}}$', source, re.MULTILINE | re.DOTALL)
    assert match, f"module {name} not found"
    return match.group(0)


def test_the_deploy_role_uses_the_codeartifact_and_artifact_upload_presets() -> None:
    deploy = _module_block(_infra_source("iam_github_actions.tf"), "github_actions_role")

    assert re.search(r"^\s*codeartifact_read\s*=\s*\{\}\s*$", deploy, re.MULTILINE)
    assert re.search(r"^\s*lambda_artifact_upload\s*=\s*\{\}\s*$", deploy, re.MULTILINE)


def test_the_ci_role_grants_only_the_codeartifact_preset() -> None:
    ci = _module_block(_infra_source("iam_github_actions.tf"), "github_actions_ci_role")

    assert re.search(r"^\s*codeartifact_read\s*=\s*\{\}\s*$", ci, re.MULTILINE)
    assert "policy_statements" not in ci
    assert "lambda_artifact_upload" not in ci
    assert "spa_deploy" not in ci


def test_no_infra_file_hand_writes_a_preset_statement() -> None:
    offenders = sorted(
        f"{path.name}:{sid}"
        for path in INFRA_DIR.glob("*.tf")
        for sid in HAND_WRITTEN_PRESET_SIDS
        if re.search(rf'sid\s*=\s*"{sid}"', path.read_text(encoding="utf-8"))
    )

    assert offenders == []


def test_no_infra_file_hardcodes_the_artifacts_account() -> None:
    offenders = sorted(
        path.name for path in INFRA_DIR.glob("*.tf") if ARTIFACTS_ACCOUNT_ID in path.read_text(encoding="utf-8")
    )

    assert offenders == []


def test_the_api_zip_bucket_comes_from_the_artifact_upload_preset() -> None:
    lambda_api = _infra_source("lambda_api.tf")

    assert re.search(
        r"^\s*lambda_artifact_bucket_name\s*=\s*module\.github_actions_role\.lambda_artifact_bucket_name\s*$",
        lambda_api,
        re.MULTILINE,
    )
    assert "webbpulse-lambda-artifacts-" not in lambda_api


def test_the_e2e_statements_come_from_the_api_module_and_reach_only_the_deploy_role() -> None:
    roles = _infra_source("iam_github_actions.tf")
    isolation = _infra_source("e2e_isolation.tf")

    assert re.search(
        r"github_actions_e2e_statements\s*=\s*concat\(module\.api\.e2e_reader_policy_statements,\s*"
        r"local\.e2e_isolation_statements\)",
        roles,
    )
    assert "local.github_actions_e2e_statements" in _module_block(roles, "github_actions_role")
    assert "github_actions_e2e_statements" not in _module_block(roles, "github_actions_ci_role")
    assert re.search(
        r'^\s*e2e_isolation_enabled\s*=\s*contains\(\["staging", "production"\], var\.environment\)\s*$',
        isolation,
        re.MULTILINE,
    )
    assert "] : statement if local.e2e_isolation_enabled]" in isolation


def test_the_deploy_role_invokes_only_qualified_api_function_arns() -> None:
    roles = _infra_source("iam_github_actions.tf")
    deploy = _module_block(roles, "github_actions_role")

    assert re.search(
        r'sid\s*=\s*"SmokeInvokeApi"\s*'
        r'actions\s*=\s*\["lambda:InvokeFunction"\]\s*'
        r'resources\s*=\s*\["\$\{module\.api_lambda\.function_arn\}:\*"\]',
        deploy,
    )
    assert roles.count("lambda:InvokeFunction") == 1
