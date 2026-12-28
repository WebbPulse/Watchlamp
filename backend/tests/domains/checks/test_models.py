"""Validation of the check configuration model."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.domains.checks.models import CheckConfig, JsonPathAssertion, StatusRange


def test_defaults() -> None:
    """A bare URL gets a 10 s timeout, 200-399 as healthy and no redirects."""
    config = CheckConfig.model_validate({"url": "https://example.com/"})
    assert config.method == "GET"
    assert config.timeout_ms == 10_000
    assert config.follow_redirects is False
    assert config.accepts_status(200)
    assert config.accepts_status(399)
    assert not config.accepts_status(400)


@pytest.mark.parametrize("timeout_ms", [0, 30_001])
def test_timeout_bounds(timeout_ms: int) -> None:
    """The timeout must be positive and at most 30 s."""
    with pytest.raises(ValidationError):
        CheckConfig.model_validate({"url": "https://example.com/", "timeout_ms": timeout_ms})


def test_timeout_maximum_is_accepted() -> None:
    """Exactly 30 s is allowed."""
    assert CheckConfig.model_validate({"url": "https://example.com/", "timeout_ms": 30_000}).timeout_ms == 30_000


def test_expected_status_mixes_codes_and_ranges() -> None:
    """Expected statuses accept single codes and inclusive ranges together."""
    config = CheckConfig.model_validate(
        {"url": "https://example.com/", "expected_status": [204, {"low": 300, "high": 302}]}
    )
    assert config.accepts_status(204)
    assert config.accepts_status(301)
    assert not config.accepts_status(200)


def test_reversed_range_is_rejected() -> None:
    """A range whose low bound exceeds its high bound is invalid."""
    with pytest.raises(ValidationError):
        StatusRange(low=500, high=400)


@pytest.mark.parametrize("url", ["ftp://example.com/", "file:///etc/passwd", "not a url"])
def test_only_http_urls(url: str) -> None:
    """Only http and https URLs are valid check targets."""
    with pytest.raises(ValidationError):
        CheckConfig.model_validate({"url": url})


@pytest.mark.parametrize("name", ["Host", " host "])
def test_host_header_cannot_be_overridden(name: str) -> None:
    """The Host header always comes from the URL."""
    with pytest.raises(ValidationError, match="Host"):
        CheckConfig.model_validate({"url": "https://example.com/", "headers": {name: "internal"}})


@pytest.mark.parametrize("path", ["$", "$.status", "$.data[0].name", "$.a-b"])
def test_supported_json_paths(path: str) -> None:
    """The supported subset is `$` with `.name` and `[index]` steps."""
    assert JsonPathAssertion(path=path).path == path


@pytest.mark.parametrize("path", ["status", "$..status", "$.data[*]", "$['a']", "$.a[?(@.b)]"])
def test_unsupported_json_paths(path: str) -> None:
    """Anything outside the subset is rejected up front."""
    with pytest.raises(ValidationError):
        JsonPathAssertion(path=path)


def test_assertion_is_discriminated_by_kind() -> None:
    """The assertion union picks its model from `kind`."""
    config = CheckConfig.model_validate(
        {"url": "https://example.com/", "assertion": {"kind": "json_path", "path": "$.ok", "equals": True}}
    )
    assert isinstance(config.assertion, JsonPathAssertion)
    assert config.assertion.checks_value


@pytest.mark.parametrize(
    "assertion",
    [
        {"kind": "keyword", "keyword": "ok"},
        {"kind": "keyword", "keyword": "error", "match": "not_contains"},
        {"kind": "json_path", "path": "$.ok"},
        {"kind": "json_path", "path": "$.ok", "equals": None},
        {"kind": "json_path", "path": "$.ok", "equals": {"a": [1, None]}},
    ],
)
def test_assertion_survives_being_stored(assertion: dict[str, object]) -> None:
    """An assertion serializes to what was given, so a path check never turns into a null check."""
    config = CheckConfig.model_validate({"url": "https://example.com/", "assertion": assertion})
    stored = CheckConfig.model_validate_json(config.model_dump_json())
    assert stored == config
    assert stored.model_dump(mode="json")["assertion"] == assertion
    if isinstance(config.assertion, JsonPathAssertion):
        assert isinstance(stored.assertion, JsonPathAssertion)
        assert stored.assertion.checks_value is config.assertion.checks_value


def test_unknown_keyword_match_is_rejected() -> None:
    """A keyword is matched as contained or not contained, nothing else."""
    with pytest.raises(ValidationError):
        CheckConfig.model_validate(
            {"url": "https://example.com/", "assertion": {"kind": "keyword", "keyword": "ok", "match": "regex"}}
        )
