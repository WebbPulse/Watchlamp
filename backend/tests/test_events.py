"""The product bus publisher, against moto's EventBridge and a refusing client."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import boto3
import pytest
from moto import mock_aws

from app.events import (
    EVENT_SOURCE,
    BusEventPublisher,
    EventPublishError,
    InMemoryEventPublisher,
    NoopEventPublisher,
    PublishedEvent,
    PutEventsEntry,
    event_publisher,
)
from app.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

BUS = "watchlamp-test"


@pytest.fixture
def events_mock(aws_credentials: None) -> Iterator[None]:
    """Run the test inside moto with fake credentials.

    Args:
        aws_credentials: The fake credentials fixture.

    Yields:
        Nothing.
    """
    _ = aws_credentials
    with mock_aws():
        yield


class RecordingClient:
    """An EventBridge client that records each request and answers with a fixed failure count.

    Attributes:
        entries: The entries of every request, in order.
        failed: The `FailedEntryCount` each response reports.
    """

    def __init__(self, failed: int = 0) -> None:
        """Start with nothing recorded.

        Args:
            failed: The `FailedEntryCount` to report.
        """
        self.entries: list[PutEventsEntry] = []
        self.failed = failed

    def put_events(self, *, Entries: Sequence[PutEventsEntry]) -> Mapping[str, object]:  # noqa: N803
        """Record the entries.

        Args:
            Entries: The events.

        Returns:
            A response reporting the configured failure count.
        """
        self.entries.extend(Entries)
        return {"FailedEntryCount": self.failed, "Entries": []}


def test_an_event_goes_to_the_named_bus_with_a_json_detail() -> None:
    """One publish is one entry on the bus, from `watchlamp`, with the detail as JSON."""
    client = RecordingClient()

    BusEventPublisher(BUS, client).publish("incident.opened", {"org_id": "org-a", "monitor_ids": ["m1"]})

    [entry] = client.entries
    assert entry["EventBusName"] == BUS
    assert entry["Source"] == EVENT_SOURCE
    assert entry["DetailType"] == "incident.opened"
    assert json.loads(entry["Detail"]) == {"org_id": "org-a", "monitor_ids": ["m1"]}


def test_a_refused_entry_raises() -> None:
    """A put the bus reports as failed is an error, not a silent drop."""
    with pytest.raises(EventPublishError):
        BusEventPublisher(BUS, RecordingClient(failed=1)).publish("incident.opened", {"org_id": "org-a"})


@pytest.mark.usefixtures("events_mock")
def test_the_real_client_puts_on_the_bus() -> None:
    """The request shape is one the EventBridge API accepts."""
    client = boto3.client("events", region_name="us-west-2")
    client.create_event_bus(Name=BUS)

    BusEventPublisher(BUS, client).publish("incident.resolved", {"org_id": "org-a", "monitor_id": None})


def test_no_bus_drops_events() -> None:
    """Where no bus is named, as in local runs, events go nowhere."""
    assert isinstance(event_publisher(Settings(event_bus_name="")), NoopEventPublisher)


@pytest.mark.usefixtures("events_mock")
def test_a_named_bus_gets_the_bus_publisher() -> None:
    """Naming the bus wires the EventBridge publisher."""
    assert isinstance(event_publisher(Settings(event_bus_name=BUS)), BusEventPublisher)


def test_the_in_memory_publisher_records_in_order() -> None:
    """Tests read back exactly what was published."""
    publisher = InMemoryEventPublisher()

    publisher.publish("incident.opened", {"org_id": "org-a"})
    publisher.publish("incident.resolved", {"org_id": "org-a"})

    assert publisher.published == [
        PublishedEvent(detail_type="incident.opened", detail={"org_id": "org-a"}),
        PublishedEvent(detail_type="incident.resolved", detail={"org_id": "org-a"}),
    ]
