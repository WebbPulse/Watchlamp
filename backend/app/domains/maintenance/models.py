"""Maintenance windows: what a tenant schedules, and the window it gets back.

A window names the monitors it covers and a half-open interval, `[starts_at, ends_at)`.
Nothing is flipped on the monitors themselves: whoever needs to know whether a monitor is
under maintenance asks the windows, through `suppression`.
"""

from datetime import datetime, timedelta
from typing import Annotated, Final, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.domains.incidents.records import ComponentId, unique_components

MaintenancePhase = Literal["scheduled", "in_progress", "completed"]
MaintenanceTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
MaintenanceDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=10_000)]
Components = Annotated[list[ComponentId], Field(min_length=1, max_length=100)]

MAX_WINDOW: Final = timedelta(days=14)
"""The longest a single window may run."""


def check_interval(starts_at: datetime, ends_at: datetime) -> None:
    """Refuse a window that ends before it starts or runs past the longest allowed.

    Args:
        starts_at: When the window opens.
        ends_at: When it closes.

    Raises:
        ValueError: When `ends_at` is not after `starts_at` or the window is too long.
    """
    if ends_at <= starts_at:
        msg = "ends_at must be after starts_at"
        raise ValueError(msg)
    if ends_at - starts_at > MAX_WINDOW:
        msg = f"a maintenance window may run at most {MAX_WINDOW.days} days"
        raise ValueError(msg)


class _Strict(BaseModel):
    """A model that refuses unknown fields."""

    model_config = ConfigDict(extra="forbid")


class MaintenanceCreate(_Strict):
    """A maintenance window a tenant schedules.

    Attributes:
        title: A short public headline.
        description: Markdown shown on the status page, stored as written and sanitized when the page is rendered.
        starts_at: When the window opens, timezone-aware.
        ends_at: When it closes, timezone-aware.
        components: The monitors it covers.
    """

    title: MaintenanceTitle
    description: MaintenanceDescription = ""
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    components: Components

    @field_validator("components")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        """Drop repeated component ids.

        Args:
            value: The component ids as written.

        Returns:
            The ids without repeats.
        """
        return unique_components(value)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        """Refuse a window that ends before it starts or runs too long.

        Returns:
            The body unchanged.
        """
        check_interval(self.starts_at, self.ends_at)
        return self


class MaintenanceUpdate(_Strict):
    """A change to a scheduled window, made against the version the caller read.

    Attributes:
        version: The version the change was based on.
        title: A new headline, or None to keep it.
        description: A new description, or None to keep it.
        starts_at: A new opening time, or None to keep it.
        ends_at: A new closing time, or None to keep it.
        components: A new set of monitors, or None to keep it.
    """

    version: int = Field(ge=1)
    title: MaintenanceTitle | None = None
    description: MaintenanceDescription | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    components: Components | None = None

    @field_validator("components")
    @classmethod
    def _unique(cls, value: list[str] | None) -> list[str] | None:
        """Drop repeated component ids.

        Args:
            value: The component ids as written, or None to keep the stored ones.

        Returns:
            The ids without repeats, or None.
        """
        return None if value is None else unique_components(value)


class MaintenanceWindow(BaseModel):
    """A stored maintenance window, as every read returns it.

    Attributes:
        maintenance_id: The window's id.
        org_id: The owning org.
        title: The public headline.
        description: Markdown exactly as the tenant wrote it, untrusted: anything that renders it must sanitize it.
        starts_at: When it opens.
        ends_at: When it closes.
        components: The monitors it covers.
        version: Bumped on every change, for optimistic concurrency.
        created_at: When it was scheduled.
        updated_at: When it last changed.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    maintenance_id: str
    org_id: str
    title: MaintenanceTitle
    description: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    components: tuple[str, ...]
    version: int = Field(ge=1)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        """Refuse a stored window that ends before it starts or runs too long.

        Returns:
            The window unchanged.
        """
        check_interval(self.starts_at, self.ends_at)
        return self

    def is_active(self, at: datetime) -> bool:
        """Report whether the window is open at a moment.

        Args:
            at: The moment, timezone-aware.

        Returns:
            True when `starts_at <= at < ends_at`.
        """
        return self.starts_at <= at < self.ends_at

    def covers(self, monitor_id: str, at: datetime) -> bool:
        """Report whether the window suppresses a monitor at a moment.

        Args:
            monitor_id: The monitor.
            at: The moment, timezone-aware.

        Returns:
            True when the window is open and names the monitor.
        """
        return self.is_active(at) and monitor_id in self.components

    def phase(self, at: datetime) -> MaintenancePhase:
        """Return where the window stands at a moment, for the status page.

        Args:
            at: The moment, timezone-aware.

        Returns:
            `scheduled` before it opens, `in_progress` while open, `completed` after.
        """
        if at < self.starts_at:
            return "scheduled"
        return "in_progress" if at < self.ends_at else "completed"
