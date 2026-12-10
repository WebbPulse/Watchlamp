"""Shared alert event and logging fixtures."""

from __future__ import annotations

import io
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from webbpulse.logging import configure_logging

from app.domains.alerts.models import AlertAction, AlertEvent, AlertLink

if TYPE_CHECKING:
    from collections.abc import Iterator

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


@pytest.fixture
def service_logs() -> Iterator[io.StringIO]:
    """Configure logging as the worker's Lambda does, writing to a buffer, and restore it after.

    Yields:
        The buffer every log line is written to.
    """
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    quieted = {name: logging.getLogger(name).level for name in ("botocore", "urllib3", "httpx", "httpcore")}
    for name in quieted:
        logging.getLogger(name).setLevel(logging.NOTSET)
    buffer = io.StringIO()
    configure_logging(service="watchlamp-test-alert-worker", environment="test", force=True, stream=buffer)
    yield buffer
    root.handlers[:] = handlers
    root.setLevel(level)
    for name, previous in quieted.items():
        logging.getLogger(name).setLevel(previous)
