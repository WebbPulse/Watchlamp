"""Shared alert event fixtures."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.domains.alerts.models import AlertAction, AlertEvent, AlertLink

OCCURRED_AT = datetime(2026, 12, 9, 7, 4, 24, 546000, tzinfo=UTC)


def make_event(action: AlertAction = "trigger", summary: str = "api.example.com is down") -> AlertEvent:
    """Build an alert event with realistic defaults.

    Args:
        action: The event action.
        summary: The event summary.

    Returns:
        The alert event.
    """
    return AlertEvent(
        action=action,
        dedup_key="org1:mon1:inc1",
        severity="critical",
        summary=summary,
        source="watchlamp",
        monitor_id="mon1",
        org_id="org1",
        occurred_at=OCCURRED_AT,
        links=(AlertLink(href="https://app.watchlamp.dev/incidents/inc1", text="Incident"),),
        custom_details={"status_code": 503, "latency_ms": 1234.5, "region": "us-west-2", "confirmed": True},
    )


@pytest.fixture
def trigger_event() -> AlertEvent:
    """A trigger event.

    Returns:
        The alert event.
    """
    return make_event()


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on asyncio only.

    Returns:
        The backend name.
    """
    return "asyncio"
