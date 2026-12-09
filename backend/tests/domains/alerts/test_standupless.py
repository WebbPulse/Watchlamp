"""The Standupless payload mapping and response classification."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.domains.alerts.standupless import (
    SUMMARY_MAX_LENGTH,
    build_standupless_payload,
    parse_standupless_response,
)
from tests.domains.alerts.conftest import make_event

NOW = datetime(2026, 12, 9, 8, 0, 0, tzinfo=UTC)


def test_payload_has_the_pagerduty_events_v2_shape() -> None:
    """Every contract field is present and mapped from the event."""
    payload = build_standupless_payload(make_event())
    assert payload == {
        "event_action": "trigger",
        "dedup_key": "org1:mon1:inc1",
        "severity": "critical",
        "summary": "api.example.com is down",
        "source": "watchlamp",
        "timestamp": "2026-12-09T07:04:24.546Z",
        "links": [{"href": "https://app.watchlamp.dev/incidents/inc1", "text": "Incident"}],
        "custom_details": {"status_code": 503, "latency_ms": 1234.5, "region": "us-west-2", "confirmed": True},
    }


def test_trigger_and_resolve_reuse_the_dedup_key() -> None:
    """Trigger and resolve for one incident pair up on the same dedup key."""
    trigger = build_standupless_payload(make_event("trigger"))
    resolve = build_standupless_payload(make_event("resolve"))
    assert resolve["event_action"] == "resolve"
    assert trigger["dedup_key"] == resolve["dedup_key"]


def test_timestamp_is_converted_to_utc() -> None:
    """A non-UTC occurred_at renders as its UTC instant."""
    event = make_event().model_copy(update={"occurred_at": datetime.fromisoformat("2026-12-09T00:00:00-08:00")})
    assert build_standupless_payload(event)["timestamp"] == "2026-12-09T08:00:00.000Z"


def test_summary_at_the_limit_is_untouched() -> None:
    """A summary of exactly 1024 characters is sent as is."""
    summary = "x" * SUMMARY_MAX_LENGTH
    assert build_standupless_payload(make_event(summary=summary))["summary"] == summary


def test_long_summary_is_truncated_to_1024_characters() -> None:
    """A longer summary is cut to 1024 characters ending in an ellipsis."""
    sent = build_standupless_payload(make_event(summary="y" * 5000))["summary"]
    assert len(sent) == SUMMARY_MAX_LENGTH
    assert sent.endswith("…")
    assert sent[:-1] == "y" * (SUMMARY_MAX_LENGTH - 1)


def test_202_is_success_with_the_alert_id() -> None:
    """A 202 body yields the alert id, dedup key and status."""
    body = json.dumps({"alert_id": "al_1", "dedup_key": "org1:mon1:inc1", "status": "triggered"}).encode()
    result = parse_standupless_response(202, body, {})
    assert result.outcome == "success"
    assert result.alert_id == "al_1"
    assert result.dedup_key == "org1:mon1:inc1"
    assert result.alert_status == "triggered"
    assert result.error is None


@pytest.mark.parametrize("body", [b"not json", b"{}", b'{"alert_id": "al_1"}'])
def test_malformed_202_is_retryable(body: bytes) -> None:
    """A 2xx whose body does not parse is retried, which the idempotent endpoint allows."""
    result = parse_standupless_response(202, body, {})
    assert result.outcome == "retryable_failure"
    assert result.error == "malformed_response"


@pytest.mark.parametrize(("status", "error"), [(401, "invalid_key"), (403, "key_revoked")])
def test_auth_failures_are_permanent(status: int, error: str) -> None:
    """A bad or revoked key disables the sink without retrying."""
    result = parse_standupless_response(status, b'{"error": "x"}', {})
    assert result.outcome == "permanent_failure"
    assert result.error == error


def test_429_reads_retry_after_seconds() -> None:
    """A 429 is retryable after the Retry-After delay, matched case-insensitively."""
    result = parse_standupless_response(429, b"", {"retry-after": "30"}, now=NOW)
    assert result.outcome == "retryable_failure"
    assert result.error == "rate_limited"
    assert result.retry_after == 30


def test_429_reads_retry_after_http_date() -> None:
    """An HTTP-date Retry-After becomes seconds from now."""
    result = parse_standupless_response(429, b"", {"Retry-After": "Wed, 09 Dec 2026 08:02:00 GMT"}, now=NOW)
    assert result.retry_after == 120


def test_429_reads_an_http_date_with_unknown_zone_as_utc() -> None:
    """An HTTP-date in the `-0000` zone is read as UTC."""
    result = parse_standupless_response(429, b"", {"Retry-After": "Wed, 09 Dec 2026 08:01:00 -0000"}, now=NOW)
    assert result.retry_after == 60


def test_429_with_a_past_http_date_retries_immediately() -> None:
    """A Retry-After date already passed means no wait."""
    result = parse_standupless_response(429, b"", {"Retry-After": "Wed, 09 Dec 2026 07:00:00 GMT"}, now=NOW)
    assert result.retry_after == 0


@pytest.mark.parametrize("headers", [{}, {"Retry-After": "soon"}, {"Retry-After": "-5"}])
def test_429_without_a_usable_retry_after(headers: dict[str, str]) -> None:
    """A missing or unreadable Retry-After leaves the delay to the caller's backoff."""
    result = parse_standupless_response(429, b"", headers, now=NOW)
    assert result.outcome == "retryable_failure"
    assert result.retry_after is None


@pytest.mark.parametrize("status", [500, 502, 503, 504, 408])
def test_server_errors_are_retryable(status: int) -> None:
    """5xx and request timeouts retry, then dead-letter."""
    result = parse_standupless_response(status, b"", {})
    assert result.outcome == "retryable_failure"
    assert result.error == "server_error"


@pytest.mark.parametrize("status", [400, 404, 422])
def test_other_client_errors_are_permanent(status: int) -> None:
    """A rejected request will not succeed on retry."""
    result = parse_standupless_response(status, b"", {})
    assert result.outcome == "permanent_failure"
    assert result.error == "rejected"


@pytest.mark.parametrize("status", [101, 301, 304])
def test_unexpected_statuses_are_retryable(status: int) -> None:
    """Anything outside the contract retries rather than being dropped."""
    result = parse_standupless_response(status, b"", {})
    assert result.outcome == "retryable_failure"
    assert result.error == "unexpected_status"
