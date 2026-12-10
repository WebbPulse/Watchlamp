"""The Standupless on-call sink's payload and response contract (STUP-829 `POST /v1/alerts`)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, ValidationError

from app.domains.alerts.timestamps import rfc3339_utc

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.domains.alerts.models import AlertAction, AlertEvent, AlertSeverity, CustomDetailValue

SUMMARY_MAX_LENGTH = 1024
TRUNCATION_MARKER = "…"

DeliveryOutcome = Literal["success", "permanent_failure", "retryable_failure"]
DeliveryError = Literal[
    "invalid_key",
    "key_revoked",
    "rate_limited",
    "server_error",
    "rejected",
    "malformed_response",
    "unexpected_status",
]


class StanduplessLink(TypedDict):
    """A link in the PagerDuty Events v2 shape."""

    href: str
    text: str


class StanduplessAlertPayload(TypedDict):
    """The JSON body of a STUP-829 `POST /v1/alerts` request."""

    event_action: AlertAction
    dedup_key: str
    severity: AlertSeverity
    summary: str
    source: str
    timestamp: str
    links: list[StanduplessLink]
    custom_details: dict[str, CustomDetailValue]


class StanduplessAccepted(BaseModel):
    """The body Standupless answers a 202 with."""

    model_config = ConfigDict(frozen=True)

    alert_id: str
    dedup_key: str
    status: str


class StanduplessDeliveryResult(BaseModel):
    """A classified Standupless response.

    Attributes:
        outcome: Whether the alert landed, must never be retried, or may be retried.
        http_status: The response's status code.
        error: Why delivery failed, or None on success.
        alert_id: Standupless's alert id on success.
        dedup_key: The dedup key Standupless echoed on success.
        alert_status: Standupless's alert status on success.
        retry_after: Seconds to wait before retrying, when the response said.
    """

    model_config = ConfigDict(frozen=True)

    outcome: DeliveryOutcome
    http_status: int
    error: DeliveryError | None = None
    alert_id: str | None = None
    dedup_key: str | None = None
    alert_status: str | None = None
    retry_after: int | None = None


def truncate_summary(summary: str) -> str:
    """Shorten a summary to the 1024 characters the contract allows, marking the cut.

    Args:
        summary: The full summary.

    Returns:
        The summary itself when it fits, otherwise its first 1023 characters and an ellipsis.
    """
    if len(summary) <= SUMMARY_MAX_LENGTH:
        return summary
    return summary[: SUMMARY_MAX_LENGTH - len(TRUNCATION_MARKER)] + TRUNCATION_MARKER


def build_standupless_payload(event: AlertEvent) -> StanduplessAlertPayload:
    """Map an alert event onto the STUP-829 request body.

    Args:
        event: The alert to send.

    Returns:
        The request body in the PagerDuty Events v2 shape.
    """
    return StanduplessAlertPayload(
        event_action=event.action,
        dedup_key=event.dedup_key,
        severity=event.severity,
        summary=truncate_summary(event.summary),
        source=event.source,
        timestamp=rfc3339_utc(event.occurred_at),
        links=[StanduplessLink(href=link.href, text=link.text) for link in event.links],
        custom_details=dict(event.custom_details),
    )


def parse_retry_after(value: str | None, now: datetime) -> int | None:
    """Read a Retry-After header as whole seconds from now.

    Args:
        value: The header value, as delta-seconds or an HTTP date, or None when absent.
        now: The current time, for resolving an HTTP date.

    Returns:
        The non-negative delay in seconds, or None when the header is absent or unreadable.
    """
    if value is None:
        return None
    stripped = value.strip()
    if stripped.isdigit():
        return int(stripped)
    try:
        retry_at = parsedate_to_datetime(stripped)
    except (TypeError, ValueError):
        return None
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=UTC)
    return max(0, int((retry_at - now).total_seconds()))


def _header(headers: Mapping[str, str], name: str) -> str | None:
    """Look up a header by name, ignoring case.

    Args:
        headers: The response headers.
        name: The header to find.

    Returns:
        The header's value, or None when absent.
    """
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def _parse_accepted(http_status: int, body: bytes) -> StanduplessDeliveryResult:
    """Read a 2xx body into a success, or a retryable failure when it does not parse.

    Args:
        http_status: The response's status code.
        body: The raw response body.

    Returns:
        The classified result.
    """
    try:
        accepted = StanduplessAccepted.model_validate(json.loads(body))
    except (ValueError, ValidationError):
        return StanduplessDeliveryResult(
            outcome="retryable_failure", http_status=http_status, error="malformed_response"
        )
    return StanduplessDeliveryResult(
        outcome="success",
        http_status=http_status,
        alert_id=accepted.alert_id,
        dedup_key=accepted.dedup_key,
        alert_status=accepted.status,
    )


def _classify_failure(http_status: int) -> tuple[DeliveryOutcome, DeliveryError]:
    """Classify a non-2xx status code.

    Args:
        http_status: The response's status code.

    Returns:
        Whether the failure may be retried, and why it failed.
    """
    if http_status == HTTPStatus.UNAUTHORIZED:
        return "permanent_failure", "invalid_key"
    if http_status == HTTPStatus.FORBIDDEN:
        return "permanent_failure", "key_revoked"
    if http_status == HTTPStatus.TOO_MANY_REQUESTS:
        return "retryable_failure", "rate_limited"
    if http_status == HTTPStatus.REQUEST_TIMEOUT or http_status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return "retryable_failure", "server_error"
    if http_status >= HTTPStatus.BAD_REQUEST:
        return "permanent_failure", "rejected"
    return "retryable_failure", "unexpected_status"


def parse_standupless_response(
    http_status: int,
    body: bytes,
    headers: Mapping[str, str],
    now: datetime | None = None,
) -> StanduplessDeliveryResult:
    """Classify a STUP-829 response as success, permanent failure or retryable failure.

    A malformed 2xx body is retryable because the endpoint is idempotent on dedup key and action.

    Args:
        http_status: The response's status code.
        body: The raw response body.
        headers: The response headers, matched case-insensitively.
        now: The current time for resolving an HTTP-date Retry-After; defaults to now in UTC.

    Returns:
        The classified result.
    """
    if HTTPStatus.OK <= http_status < HTTPStatus.MULTIPLE_CHOICES:
        return _parse_accepted(http_status, body)
    outcome, error = _classify_failure(http_status)
    retry_after = (
        parse_retry_after(_header(headers, "Retry-After"), now or datetime.now(UTC))
        if http_status == HTTPStatus.TOO_MANY_REQUESTS
        else None
    )
    return StanduplessDeliveryResult(outcome=outcome, http_status=http_status, error=error, retry_after=retry_after)
