"""The monitor domain's models: what a tenant writes, and the monitor it gets back.

A monitor's request and assertions are a `CheckConfig`, the same schema the prober runs,
so the API and the checker cannot drift apart. Its target is vetted syntactically at write
time; the prober resolves and vets it again before every request.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, ValidationError, field_validator
from pydantic_core import InitErrorDetails, PydanticCustomError
from webbpulse.identity.crypto import SealedSecret

from app.domains.checks.headers import header_problems
from app.domains.checks.models import CheckConfig, Outcome
from app.domains.checks.ssrf import is_allowed_port, is_blocked_address

IntervalSeconds = Literal[30, 60, 180, 300]
MonitorType = Literal["http"]
MonitorStatus = Literal["pending", "up", "down", "degraded", "paused"]
MonitorName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Threshold = Annotated[int, Field(ge=1, le=10)]

DEFAULT_INTERVAL_S: Final[IntervalSeconds] = 300
DEFAULT_THRESHOLD: Final = 2
REDACTED: Final = "********"
"""What every custom header value reads as in a response."""

BLOCKED_HOST_SUFFIXES: Final = (".localhost", ".local", ".internal", ".home.arpa")


def _blocked_hostname(hostname: str) -> bool:
    """Report whether a DNS name is local by construction and never public.

    Args:
        hostname: The lowercased hostname, without a trailing dot.

    Returns:
        True for `localhost`, single-label names and reserved local suffixes.
    """
    if hostname == "localhost" or "." not in hostname:
        return True
    return hostname.endswith(BLOCKED_HOST_SUFFIXES)


def validate_target(url: HttpUrl) -> None:
    """Vet a monitor's URL without resolving it: scheme, credentials, port and literal host.

    Args:
        url: The parsed URL, already normalized so numeric IPv4 forms read as dotted quads.

    Raises:
        ValueError: When the URL embeds credentials, uses a blocked port, or names a
            blocked address or a local-only hostname.
    """
    if url.username or url.password:
        msg = "the URL must not embed credentials; send them as a header"
        raise ValueError(msg)
    port = url.port
    if port is None or not is_allowed_port(port):
        msg = f"port {port} is not allowed"
        raise ValueError(msg)
    host = (url.host or "").strip("[]").rstrip(".").lower()
    if not host:
        msg = "the URL has no host"
        raise ValueError(msg)
    try:
        address = ip_address(host)
    except ValueError:
        if _blocked_hostname(host):
            msg = f"{host} is not a public hostname"
            raise ValueError(msg) from None
        return
    if is_blocked_address(address):
        msg = f"{address} is not a public address"
        raise ValueError(msg)


def validate_headers(headers: Mapping[str, str]) -> None:
    """Refuse headers no request can carry, one error on the `headers` field for each.

    This runs on what a client writes and not on `CheckConfig`, so a monitor stored before
    the rule existed can still be read.

    Args:
        headers: The headers as given, by name.

    Raises:
        ValidationError: When a header cannot be sent. It names the header, never its value.
    """
    errors = [
        InitErrorDetails(
            type=PydanticCustomError("unsendable_header", "{problem}", {"problem": problem}),
            loc=("headers",),
            input=name,
        )
        for name, problem in header_problems(headers).items()
    ]
    if errors:
        raise ValidationError.from_exception_data(CheckConfig.__name__, errors)


def _vetted(check: CheckConfig) -> CheckConfig:
    """Vet a check's target URL and request headers.

    Args:
        check: The check as given.

    Returns:
        The check unchanged.
    """
    validate_target(check.url)
    validate_headers(check.headers)
    return check


class MonitorCreate(BaseModel):
    """The body that creates a monitor."""

    model_config = ConfigDict(extra="forbid")

    name: MonitorName
    type: MonitorType = "http"
    check: CheckConfig
    interval_s: IntervalSeconds = DEFAULT_INTERVAL_S
    threshold: Threshold = DEFAULT_THRESHOLD
    paused: bool = False

    @field_validator("check")
    @classmethod
    def _vet_check(cls, value: CheckConfig) -> CheckConfig:
        """Vet the target URL and the headers at write time.

        Args:
            value: The check as given.

        Returns:
            The check unchanged.
        """
        return _vetted(value)


class MonitorUpdate(BaseModel):
    """A partial update to a monitor, guarded by the version the caller last read.

    A field left out, or sent as null, is kept as it is. A custom header sent back as the
    redaction marker keeps its stored value, so a read-modify-write never erases a secret,
    unless the URL's scheme, host or port changes: then the marker is refused.
    """

    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    name: MonitorName | None = None
    check: CheckConfig | None = None
    interval_s: IntervalSeconds | None = None
    threshold: Threshold | None = None
    paused: bool | None = None

    @field_validator("check")
    @classmethod
    def _vet_check(cls, value: CheckConfig | None) -> CheckConfig | None:
        """Vet a replacement target URL and headers at write time.

        Args:
            value: The replacement check, or None to keep the stored one.

        Returns:
            The check unchanged.
        """
        return None if value is None else _vetted(value)


class Monitor(BaseModel):
    """A stored monitor, and the body every read returns once its secrets are redacted.

    `last_checked_at`, `last_outcome` and `last_response_ms` describe the monitor's latest
    primary check as the check engine recorded it, and are all None until its first check.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    monitor_id: str
    org_id: str
    name: MonitorName
    type: MonitorType
    check: CheckConfig
    interval_s: IntervalSeconds
    threshold: Threshold
    state: MonitorStatus
    consecutive_failures: int = Field(ge=0)
    shard_id: str | None
    paused: bool
    version: int = Field(ge=1)
    created_at: str
    updated_at: str
    last_checked_at: str | None = None
    last_outcome: Outcome | None = None
    last_response_ms: int | None = Field(default=None, ge=0)

    def redacted(self) -> Self:
        """Return a copy whose custom header values are masked.

        Returns:
            The monitor with every header value replaced by `REDACTED`.
        """
        headers = dict.fromkeys(self.check.headers, REDACTED)
        return self.model_copy(update={"check": self.check.model_copy(update={"headers": headers})})


@dataclass(frozen=True, slots=True)
class StoredMonitor:
    """A monitor as the table holds it: redacted, with each header value sealed beside it.

    Attributes:
        monitor: The monitor, every header value already `REDACTED`.
        sealed_headers: The sealed value of each custom header, by header name.
    """

    monitor: Monitor
    sealed_headers: Mapping[str, SealedSecret] = field(default_factory=dict)
