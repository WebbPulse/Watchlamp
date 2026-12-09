"""Write-time validation of monitor bodies, target vetting and header redaction."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.domains.checks.models import CheckConfig
from app.domains.monitors.models import REDACTED, MonitorCreate, MonitorUpdate, merge_redacted_headers


def _create(url: str, **overrides: object) -> MonitorCreate:
    """Validate a create body aimed at one URL.

    Args:
        url: The target URL.
        overrides: Other body fields.

    Returns:
        The validated body.
    """
    return MonitorCreate.model_validate({"name": "m", "check": {"url": url}, **overrides})


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://2130706433/",
        "http://0x7f.1/",
        "http://10.1.2.3/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://100.64.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://[::]/",
        "http://[fe80::1]/",
        "http://[fc00::1]/",
        "http://[fd00:ec2::254]/",
        "http://[::ffff:10.0.0.1]/",
        "http://[::ffff:169.254.169.254]/",
        "http://[64:ff9b::a9fe:a9fe]/",
        "http://localhost/",
        "http://api.localhost/",
        "http://printer.local/",
        "http://metadata.google.internal/",
        "http://intranet/",
    ],
)
def test_blocked_targets_are_refused(url: str) -> None:
    """Private, loopback, link-local, CGNAT, metadata and local names fail for v4 and v6."""
    with pytest.raises(ValidationError):
        _create(url)


@pytest.mark.parametrize("url", ["http://example.com:22/", "https://example.com:1023/", "http://example.com:0/"])
def test_privileged_ports_are_refused(url: str) -> None:
    """Ports other than 80, 443 and 1024-65535 are refused."""
    with pytest.raises(ValidationError):
        _create(url)


def test_embedded_credentials_are_refused() -> None:
    """A URL carrying userinfo is refused so credentials only travel as redactable headers."""
    with pytest.raises(ValidationError, match="credentials"):
        _create("https://user:pass@example.com/")


def test_non_http_schemes_are_refused() -> None:
    """Only http and https are monitorable."""
    with pytest.raises(ValidationError):
        _create("ftp://example.com/")


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/health",
        "http://example.com:8080/",
        "https://93.184.215.14/",
        "https://[2606:4700:4700::1111]/",
        "https://bücher.example/",
    ],
)
def test_public_targets_are_accepted(url: str) -> None:
    """Public hostnames and literal public addresses pass without any DNS lookup."""
    assert _create(url).check.url.host


def test_defaults_match_the_design() -> None:
    """A bare body gets a 5 minute interval, threshold 2, the 10s timeout and runs active."""
    body = _create("https://example.com/")

    assert body.interval_s == 300
    assert body.threshold == 2
    assert body.check.timeout_ms == 10_000
    assert body.paused is False


@pytest.mark.parametrize("field", [{"interval_s": 45}, {"threshold": 0}, {"threshold": 11}, {"type": "synthetic"}])
def test_out_of_range_fields_are_refused(field: dict[str, Any]) -> None:
    """Intervals outside 30s/1m/3m/5m, thresholds outside 1-10 and unbuilt types are refused."""
    with pytest.raises(ValidationError):
        _create("https://example.com/", **field)


def test_timeout_above_thirty_seconds_is_refused() -> None:
    """The per-request timeout tops out at 30 seconds."""
    with pytest.raises(ValidationError):
        MonitorCreate.model_validate({"name": "m", "check": {"url": "https://example.com/", "timeout_ms": 30_001}})


def test_update_vets_a_replacement_target() -> None:
    """A PATCH that replaces the check is vetted like a create."""
    with pytest.raises(ValidationError):
        MonitorUpdate.model_validate({"version": 1, "check": {"url": "http://10.0.0.1/"}})


def test_merge_restores_redacted_values_and_keeps_new_ones() -> None:
    """Echoed redaction markers restore stored values, and real values replace them."""
    check = CheckConfig.model_validate(
        {"url": "https://example.com/", "headers": {"Authorization": REDACTED, "X-New": "fresh"}}
    )

    merged = merge_redacted_headers(check, {"Authorization": "Bearer s3cret", "X-Old": "gone"})

    assert merged.headers == {"Authorization": "Bearer s3cret", "X-New": "fresh"}


def test_merge_refuses_a_redacted_header_with_no_stored_value() -> None:
    """A redaction marker cannot be stored as a literal header value."""
    check = CheckConfig.model_validate({"url": "https://example.com/", "headers": {"X-Unknown": REDACTED}})

    with pytest.raises(ValueError, match="X-Unknown"):
        merge_redacted_headers(check, {})
