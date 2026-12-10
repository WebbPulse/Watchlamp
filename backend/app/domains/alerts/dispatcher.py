"""The durable incident dispatcher: one SQS message per enabled sink, one queue per sink type.

Dispatch runs after the incident is stored, so it never decides whether the incident
exists, only who hears about it. An opening is suppressed while a maintenance window covers
its monitor; a resolution is always sent so every opening that went out is closed, and a
manual incident is never suppressed. Each message names the sink rather than carrying its
configuration, so a sink disabled or deleted before delivery is not delivered to.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Protocol

from pydantic import BaseModel, ConfigDict

from app.domains.alerts.models import AlertEvent  # noqa: TC001
from app.domains.alerts.records import DeliveryKind, SinkType  # noqa: TC001
from app.domains.alerts.repository import alert_sink_repository
from app.domains.incidents.dispatch import IncidentDispatch, NoopDispatcher, to_alert_event
from app.domains.incidents.models import OpenIncident
from app.domains.maintenance.repository import maintenance_repository
from app.domains.maintenance.suppression import is_suppressed

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from mypy_boto3_sqs import SQSClient

    from app.domains.alerts.records import StoredSink
    from app.domains.incidents.dispatch import IncidentDispatcher
    from app.domains.incidents.engine import MaintenanceWindows
    from app.settings import Settings

_log: Final = logging.getLogger(__name__)


class AlertMessage(BaseModel):
    """One incident change on its way to one sink, as queued.

    Attributes:
        org_id: The org that owns the incident and the sink.
        sink_id: The sink.
        sink_type: Where the sink delivers, which picks the queue.
        kind: The change.
        incident_id: The incident.
        event: The change, keyed by the incident's `dedup_key`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    org_id: str
    sink_id: str
    sink_type: SinkType
    kind: DeliveryKind
    incident_id: str
    event: AlertEvent


class SinkSource(Protocol):
    """Reads the sinks an org has enabled."""

    def enabled_for(self, org_id: str) -> list[StoredSink]:
        """Read the org's enabled sinks.

        Args:
            org_id: The org.

        Returns:
            The enabled sinks.
        """
        ...


class MessageQueue(Protocol):
    """Sends one message to a queue."""

    def send(self, queue_url: str, body: str) -> None:
        """Send the message.

        Args:
            queue_url: The queue.
            body: The message body.
        """
        ...


class SqsMessageQueue:
    """Sends messages through SQS, creating its client on first use."""

    def __init__(self, client: SQSClient | None = None) -> None:
        """Bind the queue to a client.

        Args:
            client: An SQS client, or None to create one on first send.
        """
        self._client = client
        self._lock = threading.Lock()

    def _sqs(self) -> SQSClient:
        """Return the injected client, or a default one created on first use.

        Returns:
            The client.
        """
        with self._lock:
            if self._client is None:
                import boto3  # noqa: PLC0415

                client: SQSClient = boto3.client("sqs")
                self._client = client
            return self._client

    def send(self, queue_url: str, body: str) -> None:
        """Send the message through SQS.

        Args:
            queue_url: The queue.
            body: The message body.
        """
        self._sqs().send_message(QueueUrl=queue_url, MessageBody=body)


def _utc_now() -> datetime:
    """Return the current UTC time.

    Returns:
        The time.
    """
    return datetime.now(UTC)


class QueueDispatcher:
    """Enqueues each incident change once per enabled sink with a queue."""

    def __init__(
        self,
        sinks: SinkSource,
        windows: MaintenanceWindows,
        queue: MessageQueue,
        queue_urls: Mapping[str, str],
        *,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        """Bind the dispatcher to its stores and queues.

        Args:
            sinks: Reads an org's enabled sinks.
            windows: Reads an org's maintenance windows.
            queue: Sends the messages.
            queue_urls: The queue for each sink type; a type without one is not dispatched.
            clock: The current time, for the maintenance check.
        """
        self._sinks = sinks
        self._windows = windows
        self._queue = queue
        self._queue_urls = dict(queue_urls)
        self._clock = clock

    def _suppressed(self, change: IncidentDispatch) -> bool:
        """Report whether a maintenance window holds back this change.

        Args:
            change: The change.

        Returns:
            True for the opening of a monitor's incident while a window covers the monitor.
        """
        if not isinstance(change.effect, OpenIncident) or change.monitor_id is None:
            return False
        return is_suppressed(self._windows.all_for(change.org_id), change.monitor_id, self._clock())

    def dispatch(self, change: IncidentDispatch) -> None:
        """Enqueue the change for every enabled sink whose type has a queue.

        A failed send is logged and the rest still go out, so one unreachable queue cannot
        hold back the others or the request that stored the incident.

        Args:
            change: The change, already stored.
        """
        incident_id = change.effect.incident_id
        if self._suppressed(change):
            _log.info(
                "alert suppressed by maintenance",
                extra={"org_id": change.org_id, "incident_id": incident_id, "monitor_id": change.monitor_id},
            )
            return
        event = to_alert_event(change)
        kind: DeliveryKind = "trigger" if isinstance(change.effect, OpenIncident) else "resolve"
        for stored in self._sinks.enabled_for(change.org_id):
            sink = stored.sink
            queue_url = self._queue_urls.get(sink.type)
            if not queue_url:
                _log.info("no queue for sink type", extra={"sink_type": sink.type, "sink_id": sink.sink_id})
                continue
            message = AlertMessage(
                org_id=change.org_id,
                sink_id=sink.sink_id,
                sink_type=sink.type,
                kind=kind,
                incident_id=incident_id,
                event=event,
            )
            try:
                self._queue.send(queue_url, message.model_dump_json())
            except Exception as error:  # noqa: BLE001
                _log.warning(
                    "alert enqueue failed",
                    extra={
                        "org_id": change.org_id,
                        "sink_id": sink.sink_id,
                        "incident_id": incident_id,
                        "error": type(error).__name__,
                    },
                )


def alert_dispatcher(settings: Settings) -> IncidentDispatcher:
    """Return the dispatcher for the given settings.

    Args:
        settings: The settings naming the table and the sink queues.

    Returns:
        The queue dispatcher where any sink queue is configured, the no-op one otherwise.
    """
    if not settings.alert_queue_urls:
        return NoopDispatcher()
    return QueueDispatcher(
        alert_sink_repository(settings),
        maintenance_repository(settings),
        SqsMessageQueue(),
        settings.alert_queue_urls,
    )
