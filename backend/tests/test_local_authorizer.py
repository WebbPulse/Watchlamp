"""The in-process token check runs on a local stack that asks for it, and can start nowhere else."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Literal

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity import LocalAuthorizerMiddleware
from webbpulse.identity.glue import create_identity_tables, dynamo_stores
from webbpulse.identity.storage import CredentialRecord
from webbpulse.security import hash_password

from app.domains.identity.hooks import WatchlampIdentityHooks
from app.domains.identity.users import WatchlampUser
from app.settings import Settings, get_settings, reset_settings_cache
from app.wiring import build_app
from e2e import local_app

if TYPE_CHECKING:
    from fastapi import FastAPI
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

OWNER: Final = "owner@example.com"
PASSWORD: Final = "a long enough password"  # noqa: S105
REFUSAL: Final = "only for a local stack"


def _mounted(app: FastAPI) -> bool:
    """Tell whether an application verifies tokens in process.

    Args:
        app: The application.

    Returns:
        Whether the local authorizer is in its middleware stack.
    """
    return any(entry.cls is LocalAuthorizerMiddleware for entry in app.user_middleware)


@pytest.mark.parametrize("environment", ["staging", "production", "test", None])
def test_it_refuses_to_start_outside_local(monkeypatch: pytest.MonkeyPatch, environment: str | None) -> None:
    """No environment but local starts it, and an unnamed one reads as production.

    Args:
        monkeypatch: Sets the process environment.
        environment: The environment, or None for a deployment that names none.
    """
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    if environment is not None:
        monkeypatch.setenv("ENVIRONMENT", environment)
    reset_settings_cache()
    with pytest.raises(RuntimeError, match=REFUSAL):
        local_app.build()


def test_it_refuses_to_start_in_a_lambda_function_called_local(monkeypatch: pytest.MonkeyPatch) -> None:
    """A function misnamed local is still a deployed function.

    Args:
        monkeypatch: Sets the process environment.
    """
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "watchlamp-staging-api")
    reset_settings_cache()
    with pytest.raises(RuntimeError, match=REFUSAL):
        local_app.build()


@pytest.mark.parametrize("environment", ["local", "test", "staging", "production"])
def test_the_application_itself_never_mounts_it(
    environment: Literal["local", "test", "staging", "production"],
) -> None:
    """The application that deploys carries no in-process check in any environment.

    Args:
        environment: The environment.
    """
    assert not _mounted(build_app(settings=Settings(environment=environment)))


def test_a_local_stack_lets_a_signed_in_person_read_and_refuses_everyone_else(
    monkeypatch: pytest.MonkeyPatch, dynamodb_resource: DynamoDBServiceResource, table: Table
) -> None:
    """A password sign-in's own token opens a tenant route, and an altered or missing one does not.

    Args:
        monkeypatch: Sets the process environment.
        dynamodb_resource: The mocked DynamoDB service resource.
        table: The mocked main table.
    """
    _ = table
    monkeypatch.setenv("ENVIRONMENT", "local")
    reset_settings_cache()
    prefix = get_settings().dynamodb_table_prefix
    create_identity_tables(dynamodb_resource.meta.client, prefix)
    hooks = WatchlampIdentityHooks(model=WatchlampUser, prefix=prefix)
    user_id = str(hooks.create_user(email=OWNER, attributes={"email_verified": True})["id"])
    dynamo_stores(prefix).require_credentials().put(
        CredentialRecord(
            user_id=user_id,
            credential_type="password",
            secret=hash_password(PASSWORD),
            created_at="2026-12-27T00:00:00Z",
            updated_at="2026-12-27T00:00:00Z",
        )
    )
    app = local_app.build()
    assert _mounted(app)
    with TestClient(app, base_url="https://testserver") as client:
        signed_in = client.post("/api/auth/login", json={"email": OWNER, "password": PASSWORD})
        token = signed_in.json()["access_token"]
        header, payload, signature = token.split(".")
        altered = f"{header}.{payload}.{signature[::-1]}"
        statuses = [
            client.get("/v1/monitors", headers={"authorization": f"Bearer {value}"}).status_code
            for value in (token, altered)
        ]
        anonymous = client.get("/v1/monitors").status_code

    assert statuses == [200, 401]
    assert anonymous == 401
