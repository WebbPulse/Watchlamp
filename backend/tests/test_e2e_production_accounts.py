"""The production isolation accounts are out of reach of sign-up, and the seeder of anyone else's rows.

The e2e role may write rows in production, so its grant has to name the synthetic accounts'
keys and nothing wider. The accounts sit on an RFC 2606 `.invalid` address, which registration
refuses whether or not it is open, and which no mailbox can receive a link at.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import TYPE_CHECKING, Final

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webbpulse.identity import build_dynamo_router
from webbpulse.identity.api_keys import TENANT_CLAIM
from webbpulse.identity.glue import create_identity_tables

from app.domains.identity.hooks import WatchlampIdentityHooks
from app.domains.identity.router import build_identity_settings
from app.domains.identity.users import WatchlampUser
from app.settings import get_settings
from e2e.isolation_rows import load_fixture
from e2e.seed_isolation import seed, seed_rows
from scripts.export_openapi import BACKEND_DIR

if TYPE_CHECKING:
    from pathlib import Path

    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

FIXTURE: Final = load_fixture()
ISOLATION_TF: Final = (BACKEND_DIR.parent / "infra" / "e2e_isolation.tf").read_text(encoding="utf-8")
E2E_WORKFLOW: Final = (BACKEND_DIR.parent / ".github" / "workflows" / "e2e.yml").read_text(encoding="utf-8")
EMAIL_DOMAIN: Final = "isolation.invalid"
PASSWORD: Final = "synthetic-" + "x" * 30
PARAMETER_PREFIX: Final = "/watchlamp-test/e2e/isolation"
USER_KEYS: Final = "[for tenant in local.e2e_isolation_tenants : tenant.user_id]"
ORG_KEYS: Final = '[for tenant in local.e2e_isolation_tenants : "ORG#${tenant.org_id}"]'


def statement(sid: str) -> str:
    """Cut one isolation grant out of `infra/e2e_isolation.tf`.

    Args:
        sid: The statement's sid.

    Returns:
        The statement's text.
    """
    match = re.search(rf'^    \{{\n      sid\s*=\s*"{sid}".*?^    \}},$', ISOLATION_TF, re.MULTILINE | re.DOTALL)
    assert match, sid
    return match.group(0)


def pre_suite_command() -> str:
    """Read the folded `pre-suite-command` the e2e workflow passes.

    Returns:
        The command, on one line as YAML folds it.
    """
    match = re.search(r"^      pre-suite-command: >-\n((?:        .*\n)+)", E2E_WORKFLOW, re.MULTILINE)
    assert match
    return " ".join(line.strip() for line in match.group(1).splitlines())


@pytest.fixture
def seeded(dynamodb_resource: DynamoDBServiceResource, table: Table) -> dict[str, str]:
    """Seed both accounts on the production address, as the workflow does.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.
        table: The mocked main table.

    Returns:
        Each account's email by name.
    """
    prefix = get_settings().dynamodb_table_prefix
    create_identity_tables(dynamodb_resource.meta.client, prefix)
    ssm = boto3.client("ssm")
    emails = {name: f"isolation-{name}@{EMAIL_DOMAIN}" for name in FIXTURE.tenants}
    for name, tenant in FIXTURE.tenants.items():
        value = json.dumps({"email": emails[name], "password": PASSWORD, "user_id": tenant.user_id})
        ssm.put_parameter(Name=f"{PARAMETER_PREFIX}/{name}", Type="SecureString", Value=value)
    environ = {
        "E2E_ISOLATION_SSM_PREFIX": PARAMETER_PREFIX,
        "E2E_ISOLATION_CREDENTIALS_TABLE": f"{prefix}-credentials",
        "E2E_ISOLATION_USERS_TABLE": f"{prefix}-users",
        "E2E_ISOLATION_MAIN_TABLE": table.name,
    }
    seed_rows(environ, ssm, dynamodb_resource.Table)
    seed(environ, ssm, dynamodb_resource.Table)
    return emails


def open_registration_client() -> TestClient:
    """Serve the identity routes with registration forced open, which no deployment does.

    Returns:
        The client.
    """
    prefix = get_settings().dynamodb_table_prefix
    settings = build_identity_settings(get_settings()).model_copy(update={"registration_enabled": True})
    hooks = WatchlampIdentityHooks(model=WatchlampUser, prefix=prefix)
    app = FastAPI()
    app.include_router(build_dynamo_router(settings, hooks, prefix=prefix))
    return TestClient(app)


def test_production_accounts_use_a_reserved_address() -> None:
    assert re.search(
        rf'e2e_isolation_email_domain\s*=\s*var\.environment == "production" \? "{re.escape(EMAIL_DOMAIN)}" :',
        ISOLATION_TF,
    )
    assert "@${local.e2e_isolation_email_domain}" in ISOLATION_TF


def test_the_reserved_address_signs_in(client: TestClient, seeded: dict[str, str]) -> None:
    for email in seeded.values():
        response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})

        assert response.status_code == 200


def test_registration_refuses_the_accounts_addresses(client: TestClient, seeded: dict[str, str]) -> None:
    for email in seeded.values():
        response = client.post("/api/auth/register", json={"email": email, "password": "another-" + "y" * 20})

        assert response.status_code == 403
        assert response.json()["error_code"] == "REGISTRATION_DISABLED"


def test_open_registration_still_refuses_every_reserved_domain(
    client: TestClient, dynamodb_resource: DynamoDBServiceResource, seeded: dict[str, str]
) -> None:
    intruder = "another-" + "y" * 20
    users = dynamodb_resource.Table(f"{get_settings().dynamodb_table_prefix}-users")
    before = users.scan()["Items"]
    reserved = [
        *seeded.values(),
        f"New@{EMAIL_DOMAIN.upper()}",
        f"new@{EMAIL_DOMAIN}.",
        "e2e-run@e2e.invalid",
        "a@mail.test",
        "a@mail.example",
        "a@localhost",
    ]

    answers: list[tuple[int, dict[str, object]]] = []
    for email in [*reserved, "a@example.com"]:
        with open_registration_client() as opened:
            response = opened.post(
                "/api/auth/register",
                json={"email": email, "password": intruder, "attributes": {"e2e_user": True}},
            )
        body = {name: value for name, value in response.json().items() if name != "request_id"}
        answers.append((response.status_code, body))

    ordinary = answers.pop()
    assert ordinary[0] == 403
    assert all(answer == ordinary for answer in answers)
    created = {str(item["email"]) for item in users.scan()["Items"]} - {str(item["email"]) for item in before}
    assert created == {"a@example.com"}
    for email in seeded.values():
        assert client.post("/api/auth/login", json={"email": email, "password": intruder}).status_code == 401
        assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200


def test_a_registered_account_cannot_name_a_synthetic_org(seeded: dict[str, str]) -> None:
    _ = seeded
    hooks = WatchlampIdentityHooks(model=WatchlampUser, prefix=get_settings().dynamodb_table_prefix)
    synthetic = {tenant.org_id for tenant in FIXTURE.tenants.values()}

    user = hooks.create_user(email="a@example.com", attributes={"org_id": min(synthetic)})

    assert hooks.claims_for(user)[TENANT_CLAIM] not in synthetic


def test_every_seeded_key_is_a_synthetic_accounts(
    dynamodb_resource: DynamoDBServiceResource, table: Table, seeded: dict[str, str]
) -> None:
    _ = seeded
    prefix = get_settings().dynamodb_table_prefix
    users = {tenant.user_id for tenant in FIXTURE.tenants.values()}
    orgs = {f"ORG#{tenant.org_id}" for tenant in FIXTURE.tenants.values()}

    assert {str(item["id"]) for item in dynamodb_resource.Table(f"{prefix}-users").scan()["Items"]} == users
    assert {str(item["user_id"]) for item in dynamodb_resource.Table(f"{prefix}-credentials").scan()["Items"]} == users
    assert {str(item["PK"]) for item in table.scan()["Items"]} == orgs


@pytest.mark.parametrize(
    ("sid", "actions", "resource", "keys"),
    [
        (
            "E2ESeedIsolationCredentials",
            '["dynamodb:GetItem", "dynamodb:PutItem"]',
            'module.identity.table_arns["credentials"]',
            USER_KEYS,
        ),
        ("E2ESeedIsolationUsers", '["dynamodb:PutItem"]', 'module.identity_users.table_arns["users"]', USER_KEYS),
        ("E2ESeedIsolationMonitors", '["dynamodb:PutItem"]', 'module.dynamodb.table_arns["main"]', ORG_KEYS),
    ],
)
def test_each_seed_grant_is_limited_to_the_synthetic_keys(sid: str, actions: str, resource: str, keys: str) -> None:
    grant = statement(sid)

    assert re.search(rf"^\s*actions\s*=\s*{re.escape(actions)}$", grant, re.MULTILINE)
    assert re.search(rf"^\s*resources\s*=\s*\[{re.escape(resource)}\]$", grant, re.MULTILINE)
    assert re.search(rf'^\s*"dynamodb:LeadingKeys"\s*=\s*{re.escape(keys)}$', grant, re.MULTILINE)
    assert '"ForAllValues:StringEquals"' in grant
    assert '"dynamodb:Attributes"' in grant
    assert "*" not in grant


def test_the_credential_grants_name_only_the_accounts_parameters() -> None:
    read = statement("E2EReadIsolationCredentials")
    decrypt = statement("E2EDecryptIsolationCredentials")

    assert "resources = local.e2e_isolation_parameter_arns" in read
    assert 'actions   = ["ssm:GetParameter"]' in read
    assert 'actions   = ["kms:Decrypt"]' in decrypt
    assert re.search(r'"kms:ViaService"\s*=\s*\["ssm\.\$\{var\.aws_region\}\.amazonaws\.com"\]', decrypt)
    assert re.search(r'"kms:EncryptionContext:PARAMETER_ARN"\s*=\s*local\.e2e_isolation_parameter_arns', decrypt)


@pytest.mark.parametrize(("environment", "seeds"), [("staging", True), ("production", True), ("local", False)])
def test_the_workflow_seeds_each_stage_from_its_own_names(
    tmp_path: Path,
    environment: str,
    seeds: bool,  # noqa: FBT001
) -> None:
    stub = tmp_path / "python"
    stub.write_text('#!/bin/sh\necho "$* $(env | grep ^E2E_ISOLATION | sort | tr "\\n" " ")"\n', encoding="utf-8")
    stub.chmod(0o755)
    github_env = tmp_path / "github_env"
    github_env.touch()

    result = subprocess.run(  # noqa: S603
        ["/bin/bash", "-e", "-c", pre_suite_command()],
        env={
            "PATH": f"{tmp_path}{os.pathsep}/usr/bin{os.pathsep}/bin",
            "E2E_ENVIRONMENT": environment,
            "GITHUB_ENV": str(github_env),
            "RUNNER_TEMP": str(tmp_path),
        },
        capture_output=True,
        text=True,
        check=True,
    )

    private_artifacts = f"E2E_BROWSER_ARTIFACTS_DIR={tmp_path}/e2e-browser-private"
    if not seeds:
        assert not result.stdout
        assert github_env.read_text(encoding="utf-8").splitlines() == [private_artifacts]
        return
    assert result.stdout.split() == [
        "-m",
        "e2e.seed_isolation",
        f"E2E_ISOLATION_CREDENTIALS_TABLE=watchlamp-{environment}-credentials",
        f"E2E_ISOLATION_MAIN_TABLE=watchlamp-{environment}-main",
        f"E2E_ISOLATION_SSM_PREFIX=/watchlamp-{environment}/e2e/isolation",
        f"E2E_ISOLATION_USERS_TABLE=watchlamp-{environment}-users",
    ]
    assert github_env.read_text(encoding="utf-8").splitlines() == [
        private_artifacts,
        f"E2E_ISOLATION_SSM_PREFIX=/watchlamp-{environment}/e2e/isolation",
        "E2E_ISOLATION_ENFORCE=1",
    ]
