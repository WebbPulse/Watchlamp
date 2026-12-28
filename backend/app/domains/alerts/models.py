"""The sink-neutral alert event every payload builder takes as input."""

from __future__ import annotations

from typing import Final, Literal
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

AlertAction = Literal["trigger", "acknowledge", "resolve"]
AlertSeverity = Literal["critical", "error", "warning", "info"]
CustomDetailValue = str | int | float | bool

TEST_DEDUP_PREFIX: Final = "watchlamp-test-"
"""What a test alert's dedup key starts with; an incident's is its id, which never does."""

ALLOWED_LINK_SCHEMES = frozenset({"http", "https"})


class AlertLink(BaseModel):
    """A link attached to an alert, such as the monitor or incident page."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    href: str = Field(min_length=1)
    text: str

    @field_validator("href")
    @classmethod
    def require_http_scheme(cls, value: str) -> str:
        """Reject any link that is not an absolute http or https URL.

        Args:
            value: The candidate href.

        Returns:
            The href, unchanged.

        Raises:
            ValueError: If the scheme is not http or https, or the host is missing.
        """
        parts = urlsplit(value)
        if parts.scheme.lower() not in ALLOWED_LINK_SCHEMES or not parts.netloc:
            message = "link href must be an absolute http or https URL"
            raise ValueError(message)
        return value


class AlertEvent(BaseModel):
    """One incident state change, in the shape every alert sink builds from."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    action: AlertAction
    dedup_key: str = Field(min_length=1)
    severity: AlertSeverity
    summary: str = Field(min_length=1)
    source: str = Field(min_length=1)
    monitor_id: str = Field(min_length=1)
    org_id: str = Field(min_length=1)
    occurred_at: AwareDatetime
    links: tuple[AlertLink, ...] = ()
    custom_details: dict[str, CustomDetailValue] = Field(default_factory=dict)

    @property
    def is_test(self) -> bool:
        """Whether this is a test alert someone asked for, not an incident."""
        return self.dedup_key.startswith(TEST_DEDUP_PREFIX)
