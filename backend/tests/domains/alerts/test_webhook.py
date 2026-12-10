"""The webhook body, its canonical serialisation, and signing and verification."""

from __future__ import annotations

import json

import pytest

from app.domains.alerts.webhook import (
    SIGNATURE_HEADER,
    build_webhook_payload,
    canonical_json,
    compute_signature,
    sign_webhook,
    signature_header,
    verify_webhook_signature,
)
from tests.domains.alerts.conftest import make_event

CURRENT_SIGNING_KEY = "whsec_current"
PREVIOUS_SIGNING_KEY = "whsec_previous"
SENT_AT = 1_765_263_864


def test_payload_is_versioned_and_complete() -> None:
    """The body carries version 1 and every event field."""
    payload = build_webhook_payload(make_event())
    assert payload == {
        "version": 1,
        "event_action": "trigger",
        "dedup_key": "org1:mon1:inc1",
        "severity": "critical",
        "summary": "api.example.com is down",
        "source": "watchlamp",
        "monitor_id": "mon1",
        "org_id": "org1",
        "occurred_at": "2026-12-09T07:04:24.546Z",
        "links": [{"href": "https://app.watchlamp.dev/incidents/inc1", "text": "Incident"}],
        "custom_details": {"status_code": 503, "latency_ms": 1234.5, "region": "us-west-2", "confirmed": True},
    }


def test_canonical_json_is_sorted_and_compact() -> None:
    """Keys are sorted at every level and there is no whitespace between tokens."""
    body = canonical_json(build_webhook_payload(make_event(summary="café down"))).decode()
    assert body.startswith('{"custom_details":{"confirmed":true,"latency_ms":1234.5,"region":"us-west-2"')
    assert ", " not in body
    assert ": " not in body
    assert "café" in body
    assert json.loads(body)["version"] == 1


def test_canonical_json_is_reproducible() -> None:
    """The same event serialises to identical bytes, so its signature is stable."""
    assert canonical_json(build_webhook_payload(make_event())) == canonical_json(build_webhook_payload(make_event()))


def test_known_signature_vector() -> None:
    """The signature is HMAC-SHA256 over `<t>.<body>`, matching a vector computed with openssl."""
    assert compute_signature("secret", 1, b"{}") == "1122767b193110cfec322b6f199b599edbf608ed087f2d27afb0b97d99523908"


def test_sign_then_verify_round_trips() -> None:
    """A signed webhook verifies with the same secret."""
    signed = sign_webhook(make_event(), [CURRENT_SIGNING_KEY], SENT_AT)
    assert signed["headers"]["Content-Type"] == "application/json"
    header = signed["headers"][SIGNATURE_HEADER]
    assert header.startswith(f"t={SENT_AT},v1=")
    assert verify_webhook_signature(header, signed["body"], CURRENT_SIGNING_KEY, now=SENT_AT) == "valid"


def test_tampered_body_is_rejected() -> None:
    """Changing one byte of the body breaks the signature."""
    signed = sign_webhook(make_event(), [CURRENT_SIGNING_KEY], SENT_AT)
    tampered = signed["body"].replace(b"critical", b"info")
    header = signed["headers"][SIGNATURE_HEADER]
    assert verify_webhook_signature(header, tampered, CURRENT_SIGNING_KEY, now=SENT_AT) == "signature_mismatch"


def test_wrong_secret_is_rejected() -> None:
    """A receiver with a different secret cannot verify."""
    signed = sign_webhook(make_event(), [CURRENT_SIGNING_KEY], SENT_AT)
    header = signed["headers"][SIGNATURE_HEADER]
    assert verify_webhook_signature(header, signed["body"], "whsec_other", now=SENT_AT) == "signature_mismatch"


def test_replayed_timestamp_is_rejected() -> None:
    """Altering the timestamp to dodge the window invalidates the signature."""
    body = b"{}"
    signature = compute_signature(CURRENT_SIGNING_KEY, SENT_AT, body)
    header = f"t={SENT_AT + 10},v1={signature}"
    assert verify_webhook_signature(header, body, CURRENT_SIGNING_KEY, now=SENT_AT + 10) == "signature_mismatch"


@pytest.mark.parametrize(("offset", "expected"), [(300, "valid"), (301, "timestamp_out_of_tolerance")])
def test_expired_timestamps_are_rejected(offset: int, expected: str) -> None:
    """A signature older than the tolerance is refused; exactly at the edge is allowed."""
    header = signature_header([CURRENT_SIGNING_KEY], SENT_AT, b"{}")
    assert verify_webhook_signature(header, b"{}", CURRENT_SIGNING_KEY, now=SENT_AT + offset) == expected


@pytest.mark.parametrize(("offset", "expected"), [(300, "valid"), (301, "timestamp_out_of_tolerance")])
def test_future_timestamps_are_rejected(offset: int, expected: str) -> None:
    """A signature from too far in the future is refused too."""
    header = signature_header([CURRENT_SIGNING_KEY], SENT_AT, b"{}")
    assert verify_webhook_signature(header, b"{}", CURRENT_SIGNING_KEY, now=SENT_AT - offset) == expected


def test_custom_tolerance_is_honoured() -> None:
    """The receiver can narrow the replay window."""
    header = signature_header([CURRENT_SIGNING_KEY], SENT_AT, b"{}")
    assert verify_webhook_signature(header, b"{}", CURRENT_SIGNING_KEY, now=SENT_AT + 61, tolerance=60) == (
        "timestamp_out_of_tolerance"
    )


def test_rotation_signs_with_both_secrets() -> None:
    """During rotation the header carries two v1 values and either secret verifies."""
    signed = sign_webhook(make_event(), [CURRENT_SIGNING_KEY, PREVIOUS_SIGNING_KEY], SENT_AT)
    header = signed["headers"][SIGNATURE_HEADER]
    assert header.count("v1=") == 2
    assert verify_webhook_signature(header, signed["body"], CURRENT_SIGNING_KEY, now=SENT_AT) == "valid"
    assert verify_webhook_signature(header, signed["body"], PREVIOUS_SIGNING_KEY, now=SENT_AT) == "valid"
    assert verify_webhook_signature(header, signed["body"], "whsec_other", now=SENT_AT) == "signature_mismatch"


def test_unknown_schemes_are_ignored() -> None:
    """A future scheme alongside v1 does not break today's verifiers."""
    header = signature_header([CURRENT_SIGNING_KEY], SENT_AT, b"{}") + ",v2=abc"
    assert verify_webhook_signature(header, b"{}", CURRENT_SIGNING_KEY, now=SENT_AT) == "valid"


def test_signing_needs_a_secret() -> None:
    """Signing with no secret is a programming error."""
    with pytest.raises(ValueError, match="at least one"):
        signature_header([], SENT_AT, b"{}")


VALID_HEX = "a" * 64


@pytest.mark.parametrize(
    "header",
    [
        "",
        "garbage",
        f"v1={VALID_HEX}",
        f"t={SENT_AT}",
        f"t=abc,v1={VALID_HEX}",
        f"t=-5,v1={VALID_HEX}",
        f"t={SENT_AT},t={SENT_AT},v1={VALID_HEX}",
        f"t={SENT_AT},v1=nothex",
        f"t={SENT_AT},v1={'A' * 64}",
        f"t={SENT_AT},v1={'a' * 63}",
        f"t={SENT_AT},,v1={VALID_HEX}",
        f"t={SENT_AT},=x,v1={VALID_HEX}",
    ],
)
def test_malformed_headers_are_rejected(header: str) -> None:
    """Headers missing a timestamp or v1, or with bad values, never verify."""
    assert verify_webhook_signature(header, b"{}", CURRENT_SIGNING_KEY, now=SENT_AT) == "malformed_header"
