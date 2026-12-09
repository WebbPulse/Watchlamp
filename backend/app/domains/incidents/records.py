"""Stored incidents and their human updates, and the bodies tenants write them with.

An incident is either opened by the state machine for a monitor (`source="monitor"`) or
declared by a person (`source="manual"`). Both carry the same `dedup_key` shape and the
same status lifecycle, so every sink and the status page treat them alike.
"""

from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.domains.incidents.models import Severity

UpdateStatus = Literal["investigating", "identified", "monitoring", "resolved"]
IncidentSource = Literal["monitor", "manual"]
IncidentTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
UpdateBody = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)]
ComponentId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]

MAX_COMPONENTS: Final = 100
MANUAL_DEDUP_SEGMENT: Final = "manual"
"""Where a monitor id sits in a monitor incident's `dedup_key`, a manual one says `manual`."""


def unique_components(value: list[str]) -> list[str]:
    """Drop repeated component ids, keeping the first occurrence of each.

    Args:
        value: The component ids as written.

    Returns:
        The ids in their original order without repeats.
    """
    return list(dict.fromkeys(value))


class _Strict(BaseModel):
    """A model that refuses unknown fields."""

    model_config = ConfigDict(extra="forbid")


class IncidentCreate(_Strict):
    """A manual incident a tenant declares, with its first update.

    Attributes:
        title: A short public headline.
        severity: The severity sinks receive.
        status: The first update's status; `resolved` is refused for a new incident.
        body: The first update's Markdown, sanitized before it is stored.
        components: The monitors the incident affects, for the status page.
    """

    title: IncidentTitle
    severity: Severity = "error"
    status: Literal["investigating", "identified", "monitoring"] = "investigating"
    body: UpdateBody
    components: Annotated[list[ComponentId], Field(max_length=MAX_COMPONENTS)] = Field(default_factory=list)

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


class IncidentUpdateCreate(_Strict):
    """A human update a tenant posts on an incident.

    Attributes:
        status: Where the incident stands after this update.
        body: The update's Markdown, sanitized before it is stored.
        version: The incident version the update was written against.
    """

    status: UpdateStatus
    body: UpdateBody
    version: int = Field(ge=1)


class Incident(BaseModel):
    """A stored incident, as every read returns it.

    Attributes:
        incident_id: The incident's id.
        org_id: The owning org.
        source: `monitor` for one the state machine opened, `manual` for a declared one.
        monitor_id: The monitor a `monitor` incident belongs to, None for a manual one.
        dedup_key: `<org>:<monitor or manual>:<incident_id>`, shared by every sink.
        title: The public headline.
        severity: The severity sinks receive.
        status: The latest update's status.
        components: The monitors the incident affects.
        started_at: When the outage started or the incident was declared.
        resolved_at: When it was resolved, None while open.
        version: Bumped on every update, for optimistic concurrency.
        created_at: When the record was written.
        updated_at: When the latest update was posted.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: str
    org_id: str
    source: IncidentSource
    monitor_id: str | None
    dedup_key: str
    title: IncidentTitle
    severity: Severity
    status: UpdateStatus
    components: tuple[str, ...]
    started_at: AwareDatetime
    resolved_at: AwareDatetime | None
    version: int = Field(ge=1)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @property
    def is_resolved(self) -> bool:
        """Report whether the incident is closed to further updates.

        Returns:
            True once a `resolved` update has been posted.
        """
        return self.status == "resolved"


class IncidentUpdate(BaseModel):
    """One posted update on an incident.

    Attributes:
        update_id: A ULID, unique within the incident and ordered by time.
        incident_id: The incident it belongs to.
        org_id: The owning org.
        status: The incident's status as of this update.
        body: Sanitized Markdown, safe for a public page to render.
        posted_at: When it was posted.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    update_id: str
    incident_id: str
    org_id: str
    status: UpdateStatus
    body: str
    posted_at: AwareDatetime
