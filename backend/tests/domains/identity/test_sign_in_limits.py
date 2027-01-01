"""Sign-in is refused past its limits, and Terraform gives the API function what counting them needs."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

import pytest
from botocore.client import BaseClient
from fastapi.testclient import TestClient
from webbpulse.dynamodb import table_name
from webbpulse.identity.email import EmailMessage, RecordingEmailSender
from webbpulse.identity.glue import create_identity_tables, dynamo_stores
from webbpulse.identity.router import LOGIN_EMAIL_LIMIT, LOGIN_IP_LIMIT
from webbpulse.identity.storage import CredentialRecord
from webbpulse.ratelimit import RATE_LIMIT_TABLE, TTL_ATTRIBUTE
from webbpulse.security import hash_password

from app.domains.identity.hooks import WatchlampIdentityHooks
from app.domains.identity.mail import REQUESTED_MAIL_PER_ADDRESS, capped_email_sender
from app.domains.identity.users import WatchlampUser
from app.settings import get_settings
from app.wiring import build_app
from scripts.export_openapi import BACKEND_DIR

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
OWNER: Final = "owner@example.com"
PASSWORD: Final = "a long enough password"  # noqa: S105
STARTUP_CHECK_ACTIONS: Final = frozenset({"GetItem"})


@pytest.fixture
def issuer(dynamodb_resource: DynamoDBServiceResource) -> Iterator[TestClient]:
    """Serve the application over mocked identity tables holding one account.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.

    Yields:
        A test client over the whole surface.
    """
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
    with TestClient(build_app(), base_url="https://testserver") as client:
        yield client


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Record every AWS call that names a table.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The table name and operation of each call, in order.
    """
    recorded: list[tuple[str, str]] = []
    send = vars(BaseClient)["_make_api_call"]

    def record(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Note the call, then make it.

        Args:
            self: The client making the call.
            operation_name: The API operation.
            api_params: The call's parameters.

        Returns:
            The call's own answer.
        """
        recorded.append((str(api_params.get("TableName", "")), operation_name))
        return send(self, operation_name, api_params)

    monkeypatch.setattr(BaseClient, "_make_api_call", record)
    return recorded


def _sign_in(issuer: TestClient, email: str) -> int:
    """Try to sign in with the account's password.

    Args:
        issuer: The served application.
        email: The address to sign in as.

    Returns:
        The response's status code.
    """
    return issuer.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code


def _block(source: str, header: str) -> str:
    """Cut one top-level block out of a Terraform file.

    Args:
        source: The file's text.
        header: The block's opening line, without its brace.

    Returns:
        The block's text.
    """
    match = re.search(rf"^{re.escape(header)} \{{\n.*?^\}}", source, re.DOTALL | re.MULTILINE)
    assert match is not None, header
    return match.group()


def _granted_actions() -> set[str]:
    """Read the DynamoDB actions the API role may take on the counter table.

    Returns:
        The action names without their service prefix.
    """
    policy = _block(
        (INFRA_DIR / "identity.tf").read_text(encoding="utf-8"),
        'resource "aws_iam_role_policy" "api_identity_users"',
    )
    statement = re.search(
        r'Sid\s+= "CountRateLimits"\s+Effect\s+= "Allow"\s+Action\s+= \[(?P<actions>[^\]]*)\]\s+'
        r'Resource = \[module\.rate_limits\.table_arns\["(?P<table>[^"]+)"\]\]',
        policy,
    )
    assert statement is not None
    assert statement["table"] == RATE_LIMIT_TABLE
    return set(re.findall(r'"dynamodb:(\w+)"', statement["actions"]))


@pytest.mark.usefixtures("rate_limits")
def test_one_address_is_refused_past_its_sign_in_limit(issuer: TestClient) -> None:
    allowed, _ = LOGIN_EMAIL_LIMIT

    statuses = [_sign_in(issuer, OWNER) for _ in range(allowed + 1)]

    assert statuses == [200] * allowed + [429]


@pytest.mark.usefixtures("rate_limits")
def test_one_caller_is_refused_past_its_sign_in_limit(issuer: TestClient) -> None:
    allowed, _ = LOGIN_IP_LIMIT

    statuses = [_sign_in(issuer, f"user{n}@example.com") for n in range(allowed + 1)]

    assert statuses == [401] * allowed + [429]


def test_the_api_role_may_make_exactly_the_limiter_and_startup_check_calls(
    issuer: TestClient, rate_limits: str, calls: list[tuple[str, str]]
) -> None:
    """The grant is what counting needs plus the startup table check, which runs only on Lambda."""
    allowed, _ = LOGIN_EMAIL_LIMIT

    for _ in range(allowed + 1):
        _sign_in(issuer, OWNER)

    counting = {operation for table, operation in calls if table == rate_limits}
    assert counting == {"UpdateItem"}
    assert _granted_actions() == counting | STARTUP_CHECK_ACTIONS


def test_the_api_role_may_make_exactly_the_email_cap_and_startup_check_calls(
    rate_limits: str, calls: list[tuple[str, str]]
) -> None:
    """The email cap counts with the sign-in limiter's grant, startup table check included."""
    sender = capped_email_sender(RecordingEmailSender(), get_settings())

    for _ in range(REQUESTED_MAIL_PER_ADDRESS + 1):
        sender.send(
            EmailMessage(to=OWNER, subject="Reset", text="Reset", html="Reset", tags={"purpose": "reset_password"})
        )

    counting = {operation for table, operation in calls if table == rate_limits}
    assert counting == {"UpdateItem"}
    assert _granted_actions() == counting | STARTUP_CHECK_ACTIONS


def test_terraform_names_the_table_the_function_counts_in(rate_limits: str) -> None:
    declared = _block((INFRA_DIR / "identity.tf").read_text(encoding="utf-8"), 'module "rate_limits"')
    function = _block((INFRA_DIR / "lambda_api.tf").read_text(encoding="utf-8"), 'module "api_lambda"')
    table_prefix = re.search(r"^  name_prefix = (\S+)$", declared, re.MULTILINE)
    function_prefix = re.search(r"^    DYNAMODB_TABLE_PREFIX = (\S+)$", function, re.MULTILINE)

    assert table_prefix is not None
    assert function_prefix is not None
    assert table_prefix[1] == function_prefix[1]
    assert re.findall(r"^    (\S+) = \{$", declared, re.MULTILINE) == [RATE_LIMIT_TABLE]
    assert re.search(rf'^      ttl_attribute = "{TTL_ATTRIBUTE}"$', declared, re.MULTILINE)
    assert table_name(RATE_LIMIT_TABLE, get_settings().dynamodb_table_prefix) == rate_limits
