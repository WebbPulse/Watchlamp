"""Shared fixtures: a mocked AWS environment and a client over the whole surface."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient
from webbpulse.dynamodb import create_tables

from app.db import ALL_TABLES, MAIN_TABLE
from app.settings import get_settings, reset_settings_cache
from app.wiring import build_app

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

pytest_plugins = ["webbpulse.testing"]

TEST_ENVIRONMENT = {
    "TESTING": "1",
    "DYNAMODB_TABLE_PREFIX": "watchlamp-test",
    "ENVIRONMENT": "test",
    "LOG_LEVEL": "WARNING",
    "AWS_CONFIG_FILE": os.devnull,
    "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
    "AWS_DEFAULT_REGION": "us-west-2",
}
"""What every test starts with; the AWS files point at an empty one so no profile is ever read."""


@pytest.fixture(autouse=True)
def test_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Point the settings at the test prefix and away from any local endpoint or AWS configuration.

    Every inherited `AWS_*` variable is dropped first, so a developer's profile, credentials or
    region never reach a test. A test or fixture that needs one sets it afterwards.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        Nothing; the settings cache is reset on either side of the test.
    """
    for name in [name for name in os.environ if name.startswith("AWS_")]:
        monkeypatch.delenv(name)
    for name, value in TEST_ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    for name in ("APP_SECRETS_ARN", "DYNAMODB_ENDPOINT_URL"):
        monkeypatch.delenv(name, raising=False)
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def table(dynamodb_resource: DynamoDBServiceResource) -> Table:
    """Create the single table in the package's mocked AWS.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.

    Returns:
        The created table resource.
    """
    prefix = get_settings().dynamodb_table_prefix
    create_tables(dynamodb_resource.meta.client, ALL_TABLES, prefix, wait=False, allow_aws=True)
    return dynamodb_resource.Table(MAIN_TABLE.table_name(prefix))


@pytest.fixture
def client(aws_credentials: None) -> Iterator[TestClient]:
    """Serve every domain in one process.

    Args:
        aws_credentials: The package fixture that sets fake credentials and mocks AWS.

    Yields:
        A test client over the whole surface.
    """
    _ = aws_credentials
    with TestClient(build_app()) as test_client:
        yield test_client
