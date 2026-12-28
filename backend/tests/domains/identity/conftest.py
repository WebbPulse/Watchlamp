"""Fixtures the identity tests share."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from webbpulse.ratelimit import RATE_LIMIT_TABLE, TTL_ATTRIBUTE, RateLimiter
from webbpulse.testing import create_table

from app.settings import get_settings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource


@pytest.fixture
def rate_limits(dynamodb_resource: DynamoDBServiceResource, monkeypatch: pytest.MonkeyPatch) -> str:
    """Create the counter table `infra/identity.tf` declares, without which no limit is ever reached.

    The limiter's clock and the email cap's are pinned, so a test never straddles two windows.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The table's physical name.
    """
    started = time.time()
    defaults = RateLimiter.__init__.__kwdefaults__
    assert defaults is not None
    monkeypatch.setitem(defaults, "clock", lambda: started)
    monkeypatch.setattr("webbpulse.email_cap.time", SimpleNamespace(time=lambda: started))
    name = f"{get_settings().dynamodb_table_prefix}-{RATE_LIMIT_TABLE}"
    create_table(dynamodb_resource, name, ttl_attribute=TTL_ATTRIBUTE)
    return name
