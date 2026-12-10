"""Fixtures for the monitors domain: org-bound credentials, the repository, a shard spy and keys."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import SecretStr
from webbpulse.testing import make_request_context_headers

from app.domains.monitors.repository import MonitorRepository, monitor_repository
from app.domains.monitors.router import get_shard_membership
from app.domains.monitors.secrets import MonitorHeaderOpener, monitor_header_envelope
from app.settings import get_settings, reset_settings_cache

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table
    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.monitors.models import Monitor

ORG_A = "org-a"
ORG_B = "org-b"
MASTER_KEY = "watchlamp-test-master-key-0123456789"
"""The in-memory master key every monitors test seals and opens with."""


def auth_headers(org_id: str | None, *, subject: str = "user-1") -> dict[str, str]:
    """Build the request context a gateway JWT authorizer hands the function.

    Args:
        org_id: The org the credential is bound to, or None for an unbound one.
        subject: The caller's subject.

    Returns:
        The request context header.
    """
    claims: dict[str, Any] = {"sub": subject, "exp": str(int(time.time()) + 3600)}
    if org_id is not None:
        claims["tenant_id"] = org_id
    return make_request_context_headers(extra={"authorizer": {"jwt": {"claims": claims}}})


def monitor_body(**overrides: object) -> dict[str, Any]:
    """Build a valid create body, with any field overridden.

    Args:
        overrides: Fields to replace.

    Returns:
        The request body.
    """
    body: dict[str, Any] = {
        "name": "Homepage",
        "check": {"url": "https://example.com/health", "headers": {"Authorization": "Bearer s3cret"}},
        "interval_s": 300,
    }
    body.update(overrides)
    return body


@dataclass
class RecordingShards:
    """A shard membership that records every call.

    Attributes:
        joined: The ids of monitors joined, in order.
        left: The ids of monitors that left, in order.
    """

    joined: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)

    def join(self, monitor: Monitor) -> None:
        """Record a join.

        Args:
            monitor: The monitor joining.
        """
        self.joined.append(monitor.monitor_id)

    def leave(self, monitor: Monitor) -> None:
        """Record a leave.

        Args:
            monitor: The monitor leaving.
        """
        self.left.append(monitor.monitor_id)


@pytest.fixture(autouse=True)
def master_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give the app an in-memory envelope master key instead of Secrets Manager.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        Nothing; the settings cache is reset on either side of the test.
    """
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def envelope() -> SecretEnvelope:
    """Return the monitor header envelope under the test master key.

    Returns:
        The envelope.
    """
    return monitor_header_envelope(SecretStr(MASTER_KEY))


@pytest.fixture
def opener(repository: MonitorRepository, envelope: SecretEnvelope) -> MonitorHeaderOpener:
    """Return the prober's header opener over the mocked table.

    Args:
        repository: The monitor repository.
        envelope: The monitor header envelope.

    Returns:
        The opener.
    """
    return MonitorHeaderOpener(repository, envelope)


@pytest.fixture
def repository(table: Table) -> MonitorRepository:
    """Return the monitor repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    return monitor_repository(get_settings())


@pytest.fixture
def shards(client: TestClient) -> Iterator[RecordingShards]:
    """Swap the app's shard membership for a recorder.

    Args:
        client: The test client whose app is overridden.

    Yields:
        The recorder.
    """
    recorder = RecordingShards()
    app: Any = client.app
    app.dependency_overrides[get_shard_membership] = lambda: recorder
    yield recorder
    app.dependency_overrides.pop(get_shard_membership, None)


@pytest.fixture
def create(client: TestClient, repository: MonitorRepository) -> Callable[..., dict[str, Any]]:
    """Return a helper that creates a monitor through the API and asserts it succeeded.

    Args:
        client: The test client.
        repository: The repository, requested so the table exists.

    Returns:
        A function taking an org and body overrides, returning the created monitor.
    """
    _ = repository

    def _create(org_id: str = ORG_A, **overrides: object) -> dict[str, Any]:
        """Create one monitor.

        Args:
            org_id: The org to create it in.
            overrides: Body fields to replace.

        Returns:
            The created monitor's JSON.
        """
        response = client.post("/v1/monitors", json=monitor_body(**overrides), headers=auth_headers(org_id))
        assert response.status_code == 201, response.text
        created: dict[str, Any] = response.json()
        return created

    return _create
