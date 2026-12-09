"""The alert sink worker: consumes one sink type's SQS queue and delivers through the registry.

Each record is one incident change for one sink. A transient failure is reported as a
batch item failure with its visibility pushed out on an exponential schedule, or to the
far end's Retry-After on a 429, so SQS retries it and, after the queue's receive limit,
moves it to the dead-letter queue. A permanent failure is recorded and dropped; one that
shows the sink itself is broken, such as a 401 or a target the SSRF guard refuses,
disables the sink. Every outcome is recorded on the incident's delivery record for the sink.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Final, NotRequired, Protocol, TypedDict

from pydantic import ValidationError
from webbpulse.identity.crypto import EnvelopeDecryptionFailed, MasterKeyUnavailable
from webbpulse.logging import configure_logging

from app.domains.alerts.dispatcher import AlertMessage
from app.domains.alerts.registry import (
    Delivery,
    DeliveryResult,
    PermanentDeliveryError,
    RateLimitedError,
    SinkDependencies,
    TransientDeliveryError,
    default_registry,
)
from app.domains.alerts.repository import alert_sink_repository
from app.domains.alerts.sealing import sink_sealer
from app.domains.alerts.ses import SesEmailSender
from app.settings import get_settings

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient

    from app.domains.alerts.records import DeliveryStatus, StoredSink
    from app.domains.alerts.registry import Sink, SinkConfig, SinkPlugin, SinkRegistry
    from app.domains.alerts.repository import AlertSinkRepository
    from app.domains.alerts.sealing import SinkSealer

_log: Final = logging.getLogger(__name__)

BASE_RETRY_DELAY_S: Final = 30
MAX_RETRY_DELAY_S: Final = 900
MAX_VISIBILITY_S: Final = 43_200
SQS_ARN_PARTS: Final = 6


class SqsRecord(TypedDict):
    """The fields of one SQS record the worker reads."""

    messageId: str
    receiptHandle: str
    body: str
    eventSourceARN: str
    attributes: NotRequired[dict[str, str]]


class SqsEvent(TypedDict):
    """An SQS event source mapping's batch."""

    Records: list[SqsRecord]


class BatchItemFailure(TypedDict):
    """One record to leave on the queue for a retry."""

    itemIdentifier: str


class BatchResponse(TypedDict):
    """The partial batch response the event source mapping reads."""

    batchItemFailures: list[BatchItemFailure]


class VisibilityChanger(Protocol):
    """Pushes out when a received message becomes visible again."""

    def change(self, queue_url: str, receipt_handle: str, seconds: int) -> None:
        """Set the message's visibility timeout from now.

        Args:
            queue_url: The queue.
            receipt_handle: The receipt of the message.
            seconds: How long until it is received again.
        """
        ...


class SqsVisibilityChanger:
    """Changes message visibility through SQS, creating its client on first use."""

    def __init__(self, client: SQSClient | None = None) -> None:
        """Bind the changer to a client.

        Args:
            client: An SQS client, or None to create one on first use.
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

    def change(self, queue_url: str, receipt_handle: str, seconds: int) -> None:
        """Set the message's visibility timeout from now.

        Args:
            queue_url: The queue.
            receipt_handle: The receipt of the message.
            seconds: How long until it is received again.
        """
        self._sqs().change_message_visibility(
            QueueUrl=queue_url, ReceiptHandle=receipt_handle, VisibilityTimeout=seconds
        )


class RetryLaterError(Exception):
    """The record must be retried, no sooner than `delay_s` when one is given.

    Attributes:
        delay_s: The wait the far end asked for, or None to use the retry schedule.
    """

    def __init__(self, detail: str, delay_s: float | None = None) -> None:
        """Record the reason and any requested wait.

        Args:
            detail: Why, without any secret.
            delay_s: Seconds to wait, or None.
        """
        super().__init__(detail)
        self.delay_s = delay_s


def queue_url_from_arn(arn: str) -> str:
    """Build a queue's URL from its ARN.

    Args:
        arn: `arn:<partition>:sqs:<region>:<account>:<name>`.

    Returns:
        `https://sqs.<region>.amazonaws.com/<account>/<name>`.

    Raises:
        ValueError: When the ARN is not an SQS queue ARN.
    """
    parts = arn.split(":")
    if len(parts) != SQS_ARN_PARTS or parts[2] != "sqs":
        msg = "not an SQS queue ARN"
        raise ValueError(msg)
    region, account, name = parts[3], parts[4], parts[5]
    return f"https://sqs.{region}.amazonaws.com/{account}/{name}"


def retry_delay(receive_count: int, requested: float | None) -> int:
    """Pick how long a failed record waits before its next attempt.

    Args:
        receive_count: How many times the record has been received, this time included.
        requested: The wait the far end asked for, or None.

    Returns:
        The requested wait where there is one, else 30s doubling per attempt up to 15
        minutes, always within the SQS visibility ceiling.
    """
    if requested is not None:
        return max(0, min(int(requested + 0.999), MAX_VISIBILITY_S))
    exponent = max(0, receive_count - 1)
    return min(BASE_RETRY_DELAY_S * 2**exponent, MAX_RETRY_DELAY_S)


@dataclass(frozen=True, slots=True)
class AlertWorker:
    """Delivers queued incident changes to their sinks.

    Attributes:
        repository: Reads sinks and records delivery outcomes.
        sealer: Opens sink secrets.
        registry: The sink types.
        dependencies: What sink factories draw on.
        visibility: Pushes out a failed record's next attempt.
    """

    repository: AlertSinkRepository
    sealer: SinkSealer
    registry: SinkRegistry
    dependencies: SinkDependencies
    visibility: VisibilityChanger

    def _config(self, plugin: SinkPlugin, stored: StoredSink) -> SinkConfig:
        """Rebuild a sink's configuration with its secrets opened for its own org and id.

        Args:
            plugin: The sink type's plugin.
            stored: The sink and its sealed secrets.

        Returns:
            The configuration.

        Raises:
            PermanentDeliveryError: When a secret cannot be opened or the configuration is
                no longer valid, disabling the sink.
            RetryLaterError: When the master key cannot be read right now.
        """
        sink = stored.sink
        try:
            secrets = {
                name: self.sealer.open(sink.type, org_id=sink.org_id, sink_id=sink.sink_id, field=name, sealed=sealed)
                for name, sealed in stored.sealed.items()
            }
        except MasterKeyUnavailable as error:
            msg = "the master key is unavailable"
            raise RetryLaterError(msg) from error
        except EnvelopeDecryptionFailed as error:
            msg = "the sink's secrets cannot be opened"
            raise PermanentDeliveryError(msg, disable_sink=True) from error
        try:
            return plugin.config_model.from_stored(sink.config, secrets)
        except ValidationError as error:
            msg = "the sink's configuration is no longer valid"
            raise PermanentDeliveryError(msg, disable_sink=True) from error

    async def _send(self, sink: Sink, message: AlertMessage, delivery: Delivery) -> DeliveryResult:
        """Call the sink method for the message's kind.

        Args:
            sink: The sink.
            message: The queued change.
            delivery: What to deliver.

        Returns:
            The outcome.
        """
        match message.kind:
            case "trigger":
                return await sink.trigger(delivery)
            case "update":
                return await sink.update(delivery)
            case "resolve":
                return await sink.resolve(delivery)

    def _record(
        self,
        message: AlertMessage,
        status: DeliveryStatus,
        *,
        external_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Record an attempt's outcome on the incident's delivery record and log it.

        Args:
            message: The queued change.
            status: How the attempt ended.
            external_id: The id the far end gave, if any.
            detail: Why it did not deliver, without any secret.
        """
        self.repository.record_delivery(
            message.org_id,
            message.incident_id,
            sink_id=message.sink_id,
            sink_type=message.sink_type,
            kind=message.kind,
            status=status,
            external_id=external_id,
            detail=detail,
        )
        _log.info(
            "alert delivery",
            extra={
                "org_id": message.org_id,
                "sink_id": message.sink_id,
                "sink_type": message.sink_type,
                "incident_id": message.incident_id,
                "kind": message.kind,
                "status": status,
                "detail": detail,
            },
        )

    async def deliver(self, message: AlertMessage) -> None:
        """Deliver one queued change to its sink and record the outcome.

        Args:
            message: The queued change.

        Raises:
            RetryLaterError: When the attempt failed in a way worth retrying.
        """
        stored = self.repository.find(message.org_id, message.sink_id)
        if stored is None or not stored.sink.enabled or stored.sink.type != message.sink_type:
            self._record(message, "skipped", detail="the sink is gone or disabled")
            return
        plugin = self.registry.get(message.sink_type)
        if plugin is None:
            detail = f"no sink is registered for {message.sink_type}"
            self._record(message, "retrying", detail=detail)
            raise RetryLaterError(detail)
        previous = self.repository.delivery(message.org_id, message.incident_id, message.sink_id)
        try:
            delivery = Delivery(
                sink=stored.sink,
                config=self._config(plugin, stored),
                event=message.event,
                external_id=previous.external_id if previous is not None else None,
            )
            result = await self._send(plugin.build(self.dependencies), message, delivery)
        except TransientDeliveryError as error:
            status: DeliveryStatus = "rate_limited" if isinstance(error, RateLimitedError) else "retrying"
            self._record(message, status, detail=error.detail)
            raise RetryLaterError(error.detail, error.retry_after) from error
        except PermanentDeliveryError as error:
            if error.disable_sink:
                self.repository.disable(message.org_id, message.sink_id, error.detail)
                self._record(message, "sink_disabled", detail=error.detail)
            else:
                self._record(message, "rejected", detail=error.detail)
            return
        except RetryLaterError as error:
            self._record(message, "retrying", detail=str(error))
            raise
        self._record(message, result.status, external_id=result.external_id, detail=result.detail)

    async def _process(self, record: SqsRecord) -> bool:
        """Process one record.

        Args:
            record: The SQS record.

        Returns:
            True when the record is done with, False when it must be retried.
        """
        try:
            message = AlertMessage.model_validate_json(record["body"])
        except ValidationError:
            _log.exception("unreadable alert message", extra={"message_id": record["messageId"]})
            return False
        try:
            await self.deliver(message)
        except RetryLaterError as error:
            receive_count = int(record.get("attributes", {}).get("ApproximateReceiveCount", "1"))
            self._push_out(record, retry_delay(receive_count, error.delay_s))
            return False
        except Exception:  # noqa: BLE001
            _log.exception(
                "alert delivery failed",
                extra={"org_id": message.org_id, "sink_id": message.sink_id, "incident_id": message.incident_id},
            )
            return False
        return True

    def _push_out(self, record: SqsRecord, seconds: int) -> None:
        """Delay a failed record's next attempt, best effort.

        Args:
            record: The SQS record.
            seconds: How long to wait.
        """
        try:
            self.visibility.change(queue_url_from_arn(record["eventSourceARN"]), record["receiptHandle"], seconds)
        except Exception as error:  # noqa: BLE001
            _log.warning(
                "visibility change failed",
                extra={"message_id": record["messageId"], "error": type(error).__name__},
            )

    async def handle(self, event: SqsEvent) -> BatchResponse:
        """Process a batch, reporting the records to retry.

        Args:
            event: The SQS batch.

        Returns:
            The partial batch response.
        """
        failures: list[BatchItemFailure] = [
            {"itemIdentifier": record["messageId"]} for record in event["Records"] if not await self._process(record)
        ]
        return {"batchItemFailures": failures}


@lru_cache(maxsize=1)
def default_worker() -> AlertWorker:
    """Build the worker for the process settings, once per process.

    Returns:
        The worker.
    """
    settings = get_settings()
    configure_logging(service=f"watchlamp-{settings.environment}-alert-worker", environment=settings.environment)
    return AlertWorker(
        repository=alert_sink_repository(settings),
        sealer=sink_sealer(settings),
        registry=default_registry(),
        dependencies=SinkDependencies(email_sender=SesEmailSender(), email_from=settings.alert_email_from),
        visibility=SqsVisibilityChanger(),
    )


def handler(event: SqsEvent, context: object) -> BatchResponse:
    """Lambda entrypoint for every sink type's worker.

    Args:
        event: The SQS batch.
        context: The Lambda context, unused.

    Returns:
        The partial batch response.
    """
    del context
    return asyncio.run(default_worker().handle(event))
