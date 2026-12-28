"""The check domain's models: what to probe and what a probe found."""

import re
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    JsonValue,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

DEFAULT_TIMEOUT_MS = 10_000
MAX_TIMEOUT_MS = 30_000
MAX_REDIRECTS = 5
MAX_BODY_BYTES = 1_048_576
MAX_SHARD_SIZE = 50

HttpMethod = Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
Outcome = Literal["up", "down", "degraded"]
KeywordMatch = Literal["contains", "not_contains"]
ErrorKind = Literal[
    "timeout",
    "dns",
    "connect",
    "tls",
    "ssrf_blocked",
    "assertion_failed",
    "status_mismatch",
    "too_large",
]
StatusCode = Annotated[int, Field(ge=100, le=599)]

JSON_PATH_PATTERN = re.compile(r"^\$(?:\.[A-Za-z_][A-Za-z0-9_-]*|\[\d+\])*$")


class StatusRange(BaseModel):
    """An inclusive range of acceptable HTTP status codes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    low: StatusCode
    high: StatusCode

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        """Reject a range whose bounds are reversed.

        Returns:
            The validated range.

        Raises:
            ValueError: When `low` is greater than `high`.
        """
        if self.low > self.high:
            msg = "low must not exceed high"
            raise ValueError(msg)
        return self


def _is_contains(match: KeywordMatch) -> bool:
    """Report whether a keyword match is the default one.

    Args:
        match: The match.

    Returns:
        True for `contains`.
    """
    return match == "contains"


class KeywordAssertion(BaseModel):
    """Passes when the response body contains the keyword, case-sensitively.

    With `match` set to `not_contains` it passes when the body does not contain
    the keyword. The default match is left out when serialized, so a reader
    that predates `match` still accepts it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["keyword"] = "keyword"
    keyword: str = Field(min_length=1)
    match: KeywordMatch = Field(default="contains", exclude_if=_is_contains)


class JsonPathAssertion(BaseModel):
    """Passes when a JSON path exists in the body and, if `equals` is set, matches it.

    The path is a subset of JSONPath: `$` followed by `.name` and `[index]` steps.
    Leaving `equals` unset asserts only that the path exists; setting it to
    `None` asserts that the value is JSON `null`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["json_path"] = "json_path"
    path: str
    equals: JsonValue = None

    @field_validator("path")
    @classmethod
    def _supported_path(cls, value: str) -> str:
        """Accept only the supported JSONPath subset.

        Args:
            value: The path as given.

        Returns:
            The path unchanged.

        Raises:
            ValueError: When the path uses syntax outside the subset.
        """
        if not JSON_PATH_PATTERN.fullmatch(value):
            msg = "path must be $ followed by .name or [index] steps"
            raise ValueError(msg)
        return value

    @model_serializer(mode="wrap")
    def _omit_unset_equals(self, handler: SerializerFunctionWrapHandler):  # noqa: ANN202
        """Leave `equals` out when it was not given, so reading it back keeps the meaning.

        Args:
            handler: The default serializer.

        Returns:
            The assertion's fields.
        """
        fields: dict[str, JsonValue] = handler(self)
        if not self.checks_value:
            fields.pop("equals", None)
        return fields

    @property
    def checks_value(self) -> bool:
        """Whether `equals` was given, so the value is compared and not just located."""
        return "equals" in self.model_fields_set


Assertion = Annotated[KeywordAssertion | JsonPathAssertion, Field(discriminator="kind")]


class CheckConfig(BaseModel):
    """One HTTP check: the request to send and what counts as healthy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    method: HttpMethod = "GET"
    url: HttpUrl
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = None
    timeout_ms: int = Field(default=DEFAULT_TIMEOUT_MS, ge=1, le=MAX_TIMEOUT_MS)
    expected_status: tuple[StatusCode | StatusRange, ...] = Field(
        default=(StatusRange(low=200, high=399),),
        min_length=1,
    )
    assertion: Assertion | None = None
    follow_redirects: bool = False
    max_latency_ms: int | None = Field(default=None, ge=1)

    @field_validator("headers")
    @classmethod
    def _no_host_override(cls, value: dict[str, str]) -> dict[str, str]:
        """Refuse a caller-supplied Host header; it always names the checked host.

        Args:
            value: The headers as given.

        Returns:
            The headers unchanged.

        Raises:
            ValueError: When a header name is empty or is `Host`.
        """
        for name in value:
            if not name.strip():
                msg = "header names must not be empty"
                raise ValueError(msg)
            if name.strip().lower() == "host":
                msg = "the Host header is set from the URL"
                raise ValueError(msg)
        return value

    def accepts_status(self, status_code: int) -> bool:
        """Report whether a status code is one of the expected codes or ranges.

        Args:
            status_code: The response's status code.

        Returns:
            True when the code is expected.
        """
        for expected in self.expected_status:
            if isinstance(expected, StatusRange):
                if expected.low <= status_code <= expected.high:
                    return True
            elif expected == status_code:
                return True
        return False


class Timings(BaseModel):
    """Phase timings in milliseconds for the final request; `None` where not observed."""

    model_config = ConfigDict(frozen=True)

    dns_ms: float | None = None
    connect_ms: float | None = None
    tls_ms: float | None = None
    ttfb_ms: float | None = None


class CheckResult(BaseModel):
    """The outcome of one check, from one region."""

    model_config = ConfigDict(frozen=True)

    outcome: Outcome
    status_code: int | None
    latency_ms: float
    timings: Timings
    error_kind: ErrorKind | None
    error_detail: str | None
    final_url: str
    region: str
    checked_at: datetime
