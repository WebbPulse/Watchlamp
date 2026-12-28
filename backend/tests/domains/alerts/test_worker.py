"""The sink worker: delivery through the registry, retries, disabling, and delivery records."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import httpx
import pytest
from pydantic import SecretStr

from app.alert_worker import (
    MAX_RETRY_DELAY_S,
    MAX_TRIGGER_WAITS,
    AlertWorker,
    SqsEvent,
    SqsRecord,
    queue_url_from_arn,
    retry_delay,
)
from app.domains.alerts.dispatcher import AlertMessage
from app.domains.alerts.records import DeliveryKind, DeliveryRecord, DeliveryStatus, SinkType, StoredSink
from app.domains.alerts.registry import SinkDependencies, SinkRegistry, discover_plugins
from app.domains.alerts.repository import AlertSinkRepository, alert_sink_repository
from app.domains.alerts.sealing import EnvelopeSinkSealer
from app.settings import get_settings
from tests.domains.alerts.conftest import make_event
from tests.domains.alerts.fakes import (
    LINKS,
    ORG,
    PRIVATE_IP,
    PUBLIC_IP,
    WEBHOOK_HOST,
    WEBHOOK_SECRET,
    WEBHOOK_URL,
    FakeConfirmedRecipients,
    FakeEmailSender,
    FakeLedger,
    FakeSendCap,
    MockFactory,
    RecordingVisibility,
    make_sink,
)
from tests.domains.checks.fakes import FakeResolver

if TYPE_CHECKING:
    import io
    from collections.abc import Callable

    from mypy_boto3_dynamodb.service_resource import Table

    from app.settings import Settings

pytestmark = pytest.mark.anyio

MASTER = SecretStr("watchlamp-test-master-key-0123456789")
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
QUEUE_ARN = "arn:aws:sqs:us-west-2:123456789012:watchlamp-test-alerts-webhook"
QUEUE_URL = "https://sqs.us-west-2.amazonaws.com/123456789012/watchlamp-test-alerts-webhook"
SEALER = EnvelopeSinkSealer(MASTER)


@pytest.fixture
def repository(table: Table) -> AlertSinkRepository:
    """Return the sink repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    return alert_sink_repository(get_settings())


def _store_webhook(repository: AlertSinkRepository, *, enabled: bool = True) -> StoredSink:
    """Store a webhook sink with its URL and secret sealed.

    Args:
        repository: The sink repository.
        enabled: Whether it is enabled.

    Returns:
        The stored sink.
    """
    sink = make_sink("webhook", sink_id="s-hook", enabled=enabled).sink
    sealed = {
        name: SEALER.seal("webhook", org_id=ORG, sink_id=sink.sink_id, field=name, value=value)
        for name, value in (("url", WEBHOOK_URL), ("secret", WEBHOOK_SECRET))
    }
    stored = StoredSink(sink=sink.model_copy(update={"secrets_set": ("secret", "url")}), sealed=sealed)
    repository.create(stored)
    return stored


def _store_email(repository: AlertSinkRepository) -> StoredSink:
    """Store an email sink.

    Args:
        repository: The sink repository.

    Returns:
        The stored sink.
    """
    stored = make_sink("email", sink_id="s-mail", config={"recipients": ["oncall@example.com"]})
    repository.create(stored)
    return stored


def _worker(
    repository: AlertSinkRepository,
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    sender: FakeEmailSender | None = None,
    resolver_ip: str = PUBLIC_IP,
    cap: FakeSendCap | None = None,
) -> tuple[AlertWorker, RecordingVisibility, MockFactory]:
    """Build a worker over fakes for email, HTTP and SQS visibility, with `oncall@example.com` confirmed.

    Args:
        repository: The sink repository.
        handler: Answers webhook requests.
        sender: The email sender, or None for a fresh fake.
        resolver_ip: Where the webhook host resolves.
        cap: The org's email allowance, or None for a roomy one.

    Returns:
        The worker, its visibility recorder and its transport factory.
    """
    visibility = RecordingVisibility()
    factory = MockFactory(handler)
    worker = AlertWorker(
        repository=repository,
        sealer=SEALER,
        registry=SinkRegistry(discover_plugins()),
        dependencies=SinkDependencies(
            email_sender=sender or FakeEmailSender(),
            email_from="alerts@watchlamp.dev",
            email_recipients=FakeConfirmedRecipients(frozenset({"oncall@example.com"})),
            email_cap=cap if cap is not None else FakeSendCap(),
            email_links=LINKS,
            email_ledger=FakeLedger(),
            resolver=FakeResolver({WEBHOOK_HOST: [[resolver_ip]]}),
            transport_factory=factory,
            clock=lambda: NOW,
        ),
        visibility=visibility,
    )
    return worker, visibility, factory


def _event(stored: StoredSink, kind: DeliveryKind = "trigger", *, receive_count: int = 1) -> SqsEvent:
    """Build an SQS batch of one message for a sink.

    Args:
        stored: The sink.
        kind: The change.
        receive_count: How many times the message has been received.

    Returns:
        The batch.
    """
    message = AlertMessage(
        org_id=ORG,
        sink_id=stored.sink.sink_id,
        sink_type=stored.sink.type,
        kind=kind,
        incident_id="inc-1",
        event=make_event("resolve" if kind == "resolve" else "trigger"),
    )
    record: SqsRecord = {
        "messageId": "m-1",
        "receiptHandle": "rh-1",
        "body": message.model_dump_json(),
        "eventSourceARN": QUEUE_ARN,
        "attributes": {"ApproximateReceiveCount": str(receive_count)},
    }
    return {"Records": [record]}


async def test_a_webhook_delivery_is_recorded(repository: AlertSinkRepository) -> None:
    """A delivered webhook leaves no failure and a delivered record on the incident."""
    stored = _store_webhook(repository)
    worker, visibility, factory = _worker(repository, lambda _request: httpx.Response(200))

    response = await worker.handle(_event(stored))

    assert response == {"batchItemFailures": []}
    assert visibility.changes == []
    assert len(factory.requests) == 1
    record = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert record is not None
    assert (record.status, record.kind, record.attempts) == ("delivered", "trigger", 1)


async def test_each_change_kind_keeps_its_own_record(repository: AlertSinkRepository) -> None:
    """A trigger and a resolve are recorded apart, each with its own message id and attempts."""
    stored = _store_email(repository)
    sender = FakeEmailSender()
    worker, _, _ = _worker(repository, lambda _request: httpx.Response(200), sender=sender)

    await worker.handle(_event(stored))
    await worker.handle(_event(stored, "resolve"))

    assert len(sender.sent) == 2
    records = {record.kind: record for record in repository.deliveries(ORG, "inc-1")}
    assert {kind: (r.sink_id, r.status, r.external_id, r.attempts) for kind, r in records.items()} == {
        "trigger": ("s-mail", "delivered", "ses-1", 1),
        "resolve": ("s-mail", "delivered", "ses-2", 1),
    }


async def test_an_email_past_the_daily_cap_is_recorded_and_not_sent(repository: AlertSinkRepository) -> None:
    """A send the org's cap cannot cover is recorded as dropped for cap, and the message is done."""
    stored = _store_email(repository)
    sender = FakeEmailSender()
    worker, visibility, _ = _worker(repository, lambda _request: httpx.Response(200), sender=sender, cap=FakeSendCap(0))

    response = await worker.handle(_event(stored))

    assert response["batchItemFailures"] == []
    assert sender.sent == []
    assert visibility.changes == []
    [record] = repository.deliveries(ORG, "inc-1")
    assert (record.status, record.detail) == ("dropped_for_cap", "the org's daily alert email cap is reached")


async def test_a_late_trigger_retry_never_overwrites_a_delivered_resolve(repository: AlertSinkRepository) -> None:
    """A failing trigger attempt after the resolve leaves the resolve recorded as delivered."""
    stored = _store_webhook(repository)
    worker, _, _ = _worker(repository, lambda _request: httpx.Response(200))
    await worker.handle(_event(stored))
    await worker.handle(_event(stored, "resolve"))

    repository.record_delivery(
        ORG, "inc-1", sink_id="s-hook", sink_type="webhook", kind="trigger", status="retrying", detail="late"
    )

    resolve = repository.delivery(ORG, "inc-1", "s-hook", "resolve")
    trigger = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert resolve is not None
    assert trigger is not None
    assert (resolve.status, resolve.attempts) == ("delivered", 1)
    assert (trigger.status, trigger.attempts) == ("retrying", 2)


async def test_a_redelivered_message_is_not_sent_twice(repository: AlertSinkRepository) -> None:
    """SQS may deliver a message again after it was delivered; the far end gets it once."""
    stored = _store_webhook(repository)
    worker, _, factory = _worker(repository, lambda _request: httpx.Response(200))

    first = await worker.handle(_event(stored))
    second = await worker.handle(_event(stored, receive_count=2))

    assert first == second == {"batchItemFailures": []}
    assert len(factory.requests) == 1
    record = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert record is not None
    assert (record.status, record.attempts) == ("delivered", 1)


class _LosesDeliveredWrites(AlertSinkRepository):
    """A repository whose write of a delivered outcome fails."""

    def record_delivery(  # noqa: PLR0913
        self,
        org_id: str,
        incident_id: str,
        *,
        sink_id: str,
        sink_type: SinkType,
        kind: DeliveryKind,
        status: DeliveryStatus,
        external_id: str | None = None,
        detail: str | None = None,
    ) -> DeliveryRecord:
        """Fail a delivered outcome, record any other.

        Args:
            org_id: The org.
            incident_id: The incident.
            sink_id: The sink.
            sink_type: Where the sink delivers.
            kind: The change attempted.
            status: How the attempt ended.
            external_id: The id the far end gave, if any.
            detail: Why it did not deliver.

        Returns:
            The record as it now stands.

        Raises:
            ConnectionError: For a delivered outcome.
        """
        if status == "delivered":
            msg = "table unreachable"
            raise ConnectionError(msg)
        return super().record_delivery(
            org_id,
            incident_id,
            sink_id=sink_id,
            sink_type=sink_type,
            kind=kind,
            status=status,
            external_id=external_id,
            detail=detail,
        )


async def test_a_failed_record_write_after_delivery_is_not_retried(table: Table) -> None:
    """Once the far end accepted the change, a lost record write must not send it again."""
    _ = table
    settings: Settings = get_settings()
    repository = _LosesDeliveredWrites(
        prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url
    )
    stored = _store_webhook(repository)
    worker, visibility, factory = _worker(repository, lambda _request: httpx.Response(200))

    response = await worker.handle(_event(stored))

    assert response == {"batchItemFailures": []}
    assert visibility.changes == []
    assert len(factory.requests) == 1


async def test_a_trigger_after_its_resolve_is_dropped(repository: AlertSinkRepository) -> None:
    """A trigger that arrives after the resolve was delivered would reopen a closed incident."""
    stored = _store_webhook(repository)
    worker, _, factory = _worker(repository, lambda _request: httpx.Response(200))
    await worker.handle(_event(stored, "resolve", receive_count=MAX_TRIGGER_WAITS))
    assert len(factory.requests) == 1

    response = await worker.handle(_event(stored))

    assert response == {"batchItemFailures": []}
    assert len(factory.requests) == 1
    trigger = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert trigger is not None
    assert trigger.status == "skipped"


async def test_a_resolve_waits_while_its_trigger_is_retrying(repository: AlertSinkRepository) -> None:
    """A resolve is pushed back, unsent, until its trigger has been delivered."""
    stored = _store_webhook(repository)
    worker, visibility, factory = _worker(repository, lambda _request: httpx.Response(503))
    await worker.handle(_event(stored))
    visibility.changes.clear()

    response = await worker.handle(_event(stored, "resolve", receive_count=MAX_TRIGGER_WAITS + 2))

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}
    assert visibility.changes == [(QUEUE_URL, "rh-1", 480)]
    assert len(factory.requests) == 1
    resolve = repository.delivery(ORG, "inc-1", "s-hook", "resolve")
    assert resolve is not None
    assert resolve.status == "retrying"


async def test_a_resolve_waits_briefly_for_a_trigger_not_yet_attempted(repository: AlertSinkRepository) -> None:
    """A resolve that overtakes its trigger waits a few receives, then goes out on its own."""
    stored = _store_webhook(repository)
    worker, _, factory = _worker(repository, lambda _request: httpx.Response(200))

    held = await worker.handle(_event(stored, "resolve"))
    sent = await worker.handle(_event(stored, "resolve", receive_count=MAX_TRIGGER_WAITS))

    assert held == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}
    assert sent == {"batchItemFailures": []}
    assert len(factory.requests) == 1


async def test_a_server_error_is_retried_with_backoff(repository: AlertSinkRepository) -> None:
    """A 5xx is a batch item failure whose next attempt is pushed out on the schedule."""
    stored = _store_webhook(repository)
    worker, visibility, _ = _worker(repository, lambda _request: httpx.Response(503))

    response = await worker.handle(_event(stored, receive_count=3))

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}
    assert visibility.changes == [(QUEUE_URL, "rh-1", 120)]
    record = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert record is not None
    assert record.status == "retrying"
    stored_after = repository.find(ORG, "s-hook")
    assert stored_after is not None
    assert stored_after.sink.enabled is True


async def test_a_rate_limit_waits_for_retry_after(repository: AlertSinkRepository) -> None:
    """A 429 is retried no sooner than its Retry-After."""
    stored = _store_webhook(repository)
    worker, visibility, _ = _worker(repository, lambda _request: httpx.Response(429, headers={"Retry-After": "90"}))

    response = await worker.handle(_event(stored))

    assert response["batchItemFailures"] == [{"itemIdentifier": "m-1"}]
    assert visibility.changes == [(QUEUE_URL, "rh-1", 90)]
    record = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert record is not None
    assert record.status == "rate_limited"


async def test_a_long_retry_after_is_capped(repository: AlertSinkRepository) -> None:
    """A receiver asking for an hour is retried after the retry ceiling instead."""
    stored = _store_webhook(repository)
    worker, visibility, _ = _worker(repository, lambda _request: httpx.Response(429, headers={"Retry-After": "3600"}))

    await worker.handle(_event(stored))

    assert visibility.changes == [(QUEUE_URL, "rh-1", MAX_RETRY_DELAY_S)]


async def test_an_auth_failure_disables_the_sink(repository: AlertSinkRepository) -> None:
    """A 401 disables the sink, records why, and drops the message."""
    stored = _store_webhook(repository)
    worker, _, _ = _worker(repository, lambda _request: httpx.Response(401))

    response = await worker.handle(_event(stored))

    assert response == {"batchItemFailures": []}
    stored_after = repository.find(ORG, "s-hook")
    assert stored_after is not None
    assert stored_after.sink.enabled is False
    assert stored_after.sink.disabled_reason is not None
    assert "401" in stored_after.sink.disabled_reason
    assert stored_after.sink.version == 2
    record = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert record is not None
    assert record.status == "sink_disabled"


async def test_an_ssrf_block_at_delivery_disables_the_sink(repository: AlertSinkRepository) -> None:
    """A host that now resolves privately is never contacted, and the sink is turned off."""
    stored = _store_webhook(repository)
    worker, _, factory = _worker(repository, lambda _request: httpx.Response(200), resolver_ip=PRIVATE_IP)

    response = await worker.handle(_event(stored))

    assert response == {"batchItemFailures": []}
    assert factory.requests == []
    stored_after = repository.find(ORG, "s-hook")
    assert stored_after is not None
    assert stored_after.sink.enabled is False


async def test_a_disabled_sink_is_skipped(repository: AlertSinkRepository) -> None:
    """A sink turned off after enqueue is not delivered to."""
    stored = _store_webhook(repository, enabled=False)
    worker, _, factory = _worker(repository, lambda _request: httpx.Response(200))

    response = await worker.handle(_event(stored))

    assert response == {"batchItemFailures": []}
    assert factory.requests == []
    record = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert record is not None
    assert record.status == "skipped"


async def test_an_unreadable_message_goes_straight_back_to_the_queue(repository: AlertSinkRepository) -> None:
    """A malformed body fails and is visible again at once, so it reaches the DLQ without the backoff."""
    worker, visibility, _ = _worker(repository, lambda _request: httpx.Response(200))
    event: SqsEvent = {
        "Records": [{"messageId": "m-9", "receiptHandle": "rh-9", "body": "{}", "eventSourceARN": QUEUE_ARN}]
    }

    assert await worker.handle(event) == {"batchItemFailures": [{"itemIdentifier": "m-9"}]}
    assert visibility.changes == [(QUEUE_URL, "rh-9", 0)]


async def test_no_secret_reaches_the_delivery_record_or_logs(
    repository: AlertSinkRepository, service_logs: io.StringIO
) -> None:
    """The recorded detail and every log line, httpx's included, are free of the URL token and signing secret."""
    stored = _store_webhook(repository)
    worker, _, _ = _worker(repository, lambda _request: httpx.Response(401))

    await worker.handle(_event(stored))

    record = repository.delivery(ORG, "inc-1", "s-hook", "trigger")
    assert record is not None
    logged = service_logs.getvalue()
    assert "alert delivery" in logged
    for secret in ("t0ps3cret", WEBHOOK_SECRET):
        assert secret not in (record.detail or "")
        assert secret not in logged


def test_queue_url_is_built_from_the_source_arn() -> None:
    """The record's ARN names the queue whose visibility is changed."""
    assert queue_url_from_arn(QUEUE_ARN) == QUEUE_URL
    with pytest.raises(ValueError, match="SQS"):
        queue_url_from_arn("arn:aws:sns:us-west-2:1:topic")


@pytest.mark.parametrize(
    ("receive_count", "requested", "expected"),
    [(1, None, 30), (2, None, 60), (5, None, 480), (9, None, 900), (1, 12.2, 13), (1, 10**6, 900)],
)
def test_retry_delay_schedule(receive_count: int, requested: float | None, expected: int) -> None:
    """Backoff doubles from 30s to 15 minutes; a requested wait wins, capped at 15 minutes."""
    assert retry_delay(receive_count, requested) == expected
