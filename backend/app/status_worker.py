"""The status page renderer: re-renders `status.json` when a monitor or incident changes, and nightly.

An EventBridge rule on the product bus invokes `handler` with every `incident.*` and
`check.state_changed` event. Each event's `detail` names the org and the monitors that
changed, as `PageChange` reads it; only the org's pages showing one of them are re-rendered,
and an event naming no monitor re-renders all of the org's pages. EventBridge Scheduler
invokes it once a night with `{"action": "nightly"}`, which re-renders every page so the
daily bars roll over to the new UTC day.

Each document is written to the status page bucket under `pages/<page_id>/status.json`,
where CloudFront serves it with a 30-second cache.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import TYPE_CHECKING, Literal, TypedDict

import boto3
from pydantic import BaseModel, ConfigDict
from webbpulse.logging import configure_logging

from app.domains.incidents.repository import incident_repository
from app.domains.maintenance.repository import maintenance_repository
from app.domains.statuspages.publisher import InMemoryStatusPublisher, S3StatusPublisher, StatusPublisher
from app.domains.statuspages.refresh import StatusPageRefresher
from app.domains.statuspages.repository import status_page_repository
from app.domains.statuspages.rollups import rollup_repository
from app.settings import Settings, get_settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

logger = logging.getLogger(__name__)


class PageChange(BaseModel):
    """The `detail` of a bus event that changes what a status page shows.

    Attributes:
        org_id: The org the change belongs to.
        monitor_id: The one monitor that changed, as a state change names it.
        monitor_ids: The monitors that changed, as an incident names its components.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    org_id: str
    monitor_id: str | None = None
    monitor_ids: tuple[str, ...] = ()

    def monitors(self) -> frozenset[str]:
        """Return every monitor the change names.

        Returns:
            The monitors; empty when the change covers the whole org.
        """
        named = set(self.monitor_ids)
        if self.monitor_id is not None:
            named.add(self.monitor_id)
        return frozenset(named)


class BusEvent(TypedDict):
    """The EventBridge envelope the bus rule delivers."""

    detail: dict[str, object]


class NightlyEvent(TypedDict):
    """The payload the nightly schedule sends."""

    action: Literal["nightly"]


class RenderResponse(TypedDict):
    """What one invocation published."""

    published: list[str]


def handle(refresher: StatusPageRefresher, event: BusEvent | NightlyEvent) -> RenderResponse:
    """Re-render the pages an event affects.

    Args:
        refresher: The refresher to render and publish with.
        event: A bus event or the nightly schedule's payload.

    Returns:
        The ids of the pages published.
    """
    if "action" in event:
        return {"published": refresher.refresh_all()}
    change = PageChange.model_validate(event["detail"])
    return {"published": refresher.refresh_monitors(change.org_id, change.monitors())}


def status_publisher(settings: Settings) -> StatusPublisher:
    """Return the publisher for the given settings.

    Args:
        settings: The settings naming the status page bucket.

    Returns:
        The S3 publisher when a bucket is named, otherwise an in-memory one for local runs.
    """
    if not settings.status_page_bucket:
        return InMemoryStatusPublisher()
    client: S3Client = boto3.client("s3")
    return S3StatusPublisher(bucket=settings.status_page_bucket, client=client)


def build_refresher(settings: Settings) -> StatusPageRefresher:
    """Build the refresher over the stored pages, states, incidents, rollups and windows.

    Args:
        settings: The settings naming the table and the bucket.

    Returns:
        The refresher.
    """
    incidents = incident_repository(settings)
    return StatusPageRefresher(
        pages=status_page_repository(settings),
        states=incidents,
        incidents=incidents,
        rollups=rollup_repository(settings),
        windows=maintenance_repository(settings),
        publisher=status_publisher(settings),
    )


@lru_cache(maxsize=1)
def default_refresher() -> StatusPageRefresher:
    """Build the refresher for the process settings, once per process.

    Returns:
        The refresher.
    """
    settings = get_settings()
    configure_logging(service=f"watchlamp-{settings.environment}-status-renderer", environment=settings.environment)
    return build_refresher(settings)


def handler(event: BusEvent | NightlyEvent, context: object) -> RenderResponse:
    """Lambda entrypoint for the bus rule and the nightly schedule.

    Args:
        event: A bus event or the nightly schedule's payload.
        context: The Lambda context, unused.

    Returns:
        The ids of the pages published.
    """
    del context
    return handle(default_refresher(), event)
