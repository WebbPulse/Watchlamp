"""Validation of the alert event input model."""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from app.domains.alerts.models import AlertEvent, AlertLink
from tests.domains.alerts.conftest import make_event


@pytest.mark.parametrize("href", ["javascript:alert(1)", "data:text/html,x", "/relative", "ftp://host/x"])
def test_link_rejects_non_http_hrefs(href: str) -> None:
    """Links must be absolute http or https URLs."""
    with pytest.raises(ValidationError):
        AlertLink(href=href, text="x")


def test_event_requires_an_aware_timestamp() -> None:
    """A naive occurred_at is rejected so timestamps are never ambiguous."""
    data = make_event().model_dump()
    data["occurred_at"] = datetime(2026, 12, 9, 7, 0, 0)  # noqa: DTZ001
    with pytest.raises(ValidationError):
        AlertEvent.model_validate(data)


def test_custom_details_keep_their_scalar_types() -> None:
    """Booleans, ints, floats and strings survive validation unchanged."""
    details = make_event().custom_details
    assert details["confirmed"] is True
    assert details["status_code"] == 503
    assert isinstance(details["status_code"], int)
    assert details["latency_ms"] == 1234.5
    assert details["region"] == "us-west-2"
