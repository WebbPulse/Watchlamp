"""Tests for the single table's shared `TableSpec` declaration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from webbpulse.dynamodb import create_tables
from webbpulse.identity.api_keys import API_KEY_TABLE

from app.db import ALL_TABLES, MAIN_TABLE, TTL_ATTRIBUTE

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource

PREFIX = "watchlamp-staging"


def test_create_table_request_matches_the_deployed_shape() -> None:
    """The spec builds the same CreateTable request the hand-written definition did."""
    assert MAIN_TABLE.create_table_request(PREFIX) == {
        "TableName": "watchlamp-staging-main",
        "BillingMode": "PAY_PER_REQUEST",
        "KeySchema": [
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
    }


def test_time_to_live_request_enables_expires_at() -> None:
    """The spec enables TTL on the expiry attribute the result and rollup writers set."""
    assert MAIN_TABLE.time_to_live_request(PREFIX) == {
        "TableName": "watchlamp-staging-main",
        "TimeToLiveSpecification": {"Enabled": True, "AttributeName": TTL_ATTRIBUTE},
    }


def test_all_tables_is_the_single_table_and_the_api_keys() -> None:
    """The local bootstrap and the test suite create exactly these two tables."""
    assert ALL_TABLES == (MAIN_TABLE, API_KEY_TABLE)


def test_create_tables_builds_the_table_with_its_ttl(dynamodb_resource: DynamoDBServiceResource) -> None:
    """Creating the tables twice leaves the single table with its keys and TTL enabled.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.
    """
    client = dynamodb_resource.meta.client
    assert create_tables(client, ALL_TABLES, PREFIX, wait=False, allow_aws=True) == [
        "watchlamp-staging-main",
        "watchlamp-staging-api-keys",
    ]
    assert create_tables(client, ALL_TABLES, PREFIX, wait=False, allow_aws=True) == []
    table = client.describe_table(TableName="watchlamp-staging-main")["Table"]
    assert table.get("KeySchema") == MAIN_TABLE.key_schema()
    ttl = client.describe_time_to_live(TableName="watchlamp-staging-main")["TimeToLiveDescription"]
    assert ttl.get("TimeToLiveStatus") == "ENABLED"
    assert ttl.get("AttributeName") == TTL_ATTRIBUTE
