"""Publishing domain events to the product's EventBridge bus, behind a protocol callers write to.

Every event goes to `watchlamp-<env>`, named in `EVENT_BUS_NAME`, with source `watchlamp` and
a JSON `detail`. Rules on the bus route by `detail-type`, such as the status renderer's
`incident.*` and `check.state_changed`. Where no bus is named, as in local runs, events are
dropped; tests use the in-memory publisher.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Protocol, TypedDict

import boto3

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from app.settings import Settings

EVENT_SOURCE: Final = "watchlamp"


class EventPublishError(Exception):
    """The bus refused an event."""


class EventPublisher(Protocol):
    """Publishes one event to the product bus."""

    def publish(self, detail_type: str, detail: Mapping[str, object]) -> None:
        """Publish one event.

        Args:
            detail_type: The event's `detail-type`, which bus rules match on.
            detail: The event's JSON-serializable `detail`.
        """
        ...


class PutEventsEntry(TypedDict):
    """One entry of a `PutEvents` request."""

    Source: str
    DetailType: str
    Detail: str
    EventBusName: str


class EventPutter(Protocol):
    """The one EventBridge client call the bus publisher makes."""

    def put_events(self, *, Entries: Sequence[PutEventsEntry]) -> Mapping[str, object]:  # noqa: N803
        """Put events on a bus.

        Args:
            Entries: The events.

        Returns:
            The response, whose `FailedEntryCount` counts the events the bus refused.
        """
        ...


class BusEventPublisher:
    """Publishes each event to an EventBridge bus with one `PutEvents` call."""

    def __init__(self, bus_name: str, client: EventPutter) -> None:
        """Bind the publisher to its bus.

        Args:
            bus_name: The bus.
            client: The EventBridge client.
        """
        self._bus_name = bus_name
        self._client = client

    def publish(self, detail_type: str, detail: Mapping[str, object]) -> None:
        """Put one event on the bus.

        Args:
            detail_type: The event's `detail-type`.
            detail: The event's `detail`.

        Raises:
            EventPublishError: When the bus reports the entry as failed.
        """
        response = self._client.put_events(
            Entries=[
                {
                    "Source": EVENT_SOURCE,
                    "DetailType": detail_type,
                    "Detail": json.dumps(detail, separators=(",", ":"), default=str),
                    "EventBusName": self._bus_name,
                },
            ],
        )
        if response.get("FailedEntryCount", 0) != 0:
            msg = f"the bus refused a {detail_type} event"
            raise EventPublishError(msg)


@dataclass(frozen=True, slots=True)
class PublishedEvent:
    """One event an in-memory publisher received.

    Attributes:
        detail_type: The event's `detail-type`.
        detail: The event's `detail`.
    """

    detail_type: str
    detail: Mapping[str, object]


@dataclass(slots=True)
class InMemoryEventPublisher:
    """Records every event it is given, in order, for tests.

    Attributes:
        published: The events published so far.
    """

    published: list[PublishedEvent] = field(default_factory=list[PublishedEvent])

    def publish(self, detail_type: str, detail: Mapping[str, object]) -> None:
        """Record the event.

        Args:
            detail_type: The event's `detail-type`.
            detail: The event's `detail`.
        """
        self.published.append(PublishedEvent(detail_type=detail_type, detail=dict(detail)))


class NoopEventPublisher:
    """Drops every event, where no bus exists."""

    def publish(self, detail_type: str, detail: Mapping[str, object]) -> None:
        """Drop the event.

        Args:
            detail_type: The event's `detail-type`.
            detail: The event's `detail`.
        """
        del detail_type, detail


def event_publisher(settings: Settings) -> EventPublisher:
    """Return the publisher for the given settings.

    Args:
        settings: The settings naming the bus.

    Returns:
        The bus publisher when a bus is named, otherwise one that drops every event.
    """
    if not settings.event_bus_name:
        return NoopEventPublisher()
    client: EventPutter = boto3.client("events")
    return BusEventPublisher(settings.event_bus_name, client)
