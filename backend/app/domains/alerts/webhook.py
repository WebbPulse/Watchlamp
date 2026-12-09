"""The outbound webhook sink's versioned body and its `Watchlamp-Signature` HMAC scheme."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from typing import TYPE_CHECKING, Literal, TypedDict

from app.domains.alerts.timestamps import rfc3339_utc

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.domains.alerts.models import AlertAction, AlertEvent, AlertSeverity, CustomDetailValue

SIGNATURE_HEADER = "Watchlamp-Signature"
WEBHOOK_PAYLOAD_VERSION: Literal[1] = 1
DEFAULT_TOLERANCE_SECONDS = 300

_TIMESTAMP_PATTERN = re.compile(r"\d{1,12}")
_SIGNATURE_PATTERN = re.compile(r"[0-9a-f]{64}")

VerificationResult = Literal["valid", "malformed_header", "timestamp_out_of_tolerance", "signature_mismatch"]


class WebhookLink(TypedDict):
    """A link in the webhook body."""

    href: str
    text: str


class WebhookPayload(TypedDict):
    """Version 1 of the webhook body. Fields are only ever added within a version."""

    version: Literal[1]
    event_action: AlertAction
    dedup_key: str
    severity: AlertSeverity
    summary: str
    source: str
    monitor_id: str
    org_id: str
    occurred_at: str
    links: list[WebhookLink]
    custom_details: dict[str, CustomDetailValue]


class SignedWebhook(TypedDict):
    """A webhook body ready to POST, with the headers that go with it."""

    body: bytes
    headers: dict[str, str]


def build_webhook_payload(event: AlertEvent) -> WebhookPayload:
    """Map an alert event onto the version 1 webhook body.

    Args:
        event: The alert to send.

    Returns:
        The webhook body as a mapping.
    """
    return WebhookPayload(
        version=WEBHOOK_PAYLOAD_VERSION,
        event_action=event.action,
        dedup_key=event.dedup_key,
        severity=event.severity,
        summary=event.summary,
        source=event.source,
        monitor_id=event.monitor_id,
        org_id=event.org_id,
        occurred_at=rfc3339_utc(event.occurred_at),
        links=[WebhookLink(href=link.href, text=link.text) for link in event.links],
        custom_details=dict(event.custom_details),
    )


def canonical_json(payload: WebhookPayload) -> bytes:
    """Serialise a webhook body canonically: sorted keys, no whitespace, UTF-8.

    Args:
        payload: The webhook body.

    Returns:
        The exact bytes to sign and send.
    """
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def compute_signature(secret: str, timestamp: int, body: bytes) -> str:
    """Compute the hex HMAC-SHA256 of `<timestamp>.<body>` under a secret.

    Args:
        secret: The endpoint's signing secret.
        timestamp: The Unix time the signature is for.
        body: The raw request body.

    Returns:
        The lowercase hex digest.
    """
    signed = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()


def signature_header(secrets: Sequence[str], timestamp: int, body: bytes) -> str:
    """Build a `Watchlamp-Signature` value, one v1 entry per secret for rotation.

    Args:
        secrets: The signing secrets, current first; two during a rotation.
        timestamp: The Unix time of sending.
        body: The raw request body.

    Returns:
        The header value, such as `t=1733728000,v1=<hex>`.

    Raises:
        ValueError: If no secret is given.
    """
    if not secrets:
        message = "at least one signing secret is required"
        raise ValueError(message)
    entries = [f"t={timestamp}", *(f"v1={compute_signature(secret, timestamp, body)}" for secret in secrets)]
    return ",".join(entries)


def sign_webhook(event: AlertEvent, secrets: Sequence[str], timestamp: int) -> SignedWebhook:
    """Build, serialise and sign the webhook for an alert event.

    Args:
        event: The alert to send.
        secrets: The signing secrets, current first; two during a rotation.
        timestamp: The Unix time of sending.

    Returns:
        The body bytes and the Content-Type and signature headers.
    """
    body = canonical_json(build_webhook_payload(event))
    return SignedWebhook(
        body=body,
        headers={"Content-Type": "application/json", SIGNATURE_HEADER: signature_header(secrets, timestamp, body)},
    )


def _parse_signature_header(header: str) -> tuple[int, list[str]] | None:
    """Split a signature header into its timestamp and v1 signatures.

    Unknown schemes are ignored so a future v2 can be sent alongside v1.

    Args:
        header: The raw header value.

    Returns:
        The timestamp and v1 signatures, or None when the header is malformed.
    """
    timestamp: int | None = None
    signatures: list[str] = []
    for element in header.split(","):
        key, separator, value = element.strip().partition("=")
        if not separator or not key:
            return None
        if key == "t":
            if timestamp is not None or not _TIMESTAMP_PATTERN.fullmatch(value):
                return None
            timestamp = int(value)
        elif key == "v1":
            if not _SIGNATURE_PATTERN.fullmatch(value):
                return None
            signatures.append(value)
    if timestamp is None or not signatures:
        return None
    return timestamp, signatures


def verify_webhook_signature(
    header: str,
    body: bytes,
    secret: str,
    now: int,
    tolerance: int = DEFAULT_TOLERANCE_SECONDS,
) -> VerificationResult:
    """Check a `Watchlamp-Signature` header against the raw body a receiver got.

    Args:
        header: The `Watchlamp-Signature` header value.
        body: The raw request body, exactly as received.
        secret: The receiver's signing secret.
        now: The receiver's current Unix time.
        tolerance: How many seconds the timestamp may differ from now, in either direction.

    Returns:
        `valid` when any v1 signature matches within tolerance; otherwise why it was rejected.
    """
    parsed = _parse_signature_header(header)
    if parsed is None:
        return "malformed_header"
    timestamp, signatures = parsed
    if abs(now - timestamp) > tolerance:
        return "timestamp_out_of_tolerance"
    expected = compute_signature(secret, timestamp, body)
    matched = False
    for candidate in signatures:
        matched |= hmac.compare_digest(expected, candidate)
    return "valid" if matched else "signature_mismatch"
