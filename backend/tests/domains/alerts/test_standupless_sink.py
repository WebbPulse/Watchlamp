"""The Standupless sink: the STUP-829 request, each response code, and the worker around it."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.alert_worker import AlertWorker, RetryLaterError, SqsEvent, SqsRecord
from app.domains.alerts.dispatcher import AlertMessage
from app.domains.alerts.records import StoredSink
from app.domains.alerts.registry import (
    Delivery,
    PermanentDeliveryError,
    RateLimitedError,
    SinkDependencies,
    SinkRegistry,
    TransientDeliveryError,
    discover_plugins,
)
from app.domains.alerts.repository import AlertSinkRepository, alert_sink_repository
from app.domains.alerts.sealing import EnvelopeSinkSealer
from app.domains.alerts.sinks.standupless import StanduplessSink, StanduplessSinkConfig
from app.settings import get_settings
from tests.domains.alerts.conftest import make_event
from tests.domains.alerts.fakes import ORG, FakeEmailSender, RecordingVisibility, make_sink

if TYPE_CHECKING:
    import io
    from collections.abc import Callable

    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.alerts.models import AlertAction
    from app.domains.alerts.records import DeliveryKind

pytestmark = pytest.mark.anyio

INTAKE_URL = "https://api.staging.standupless.dev/v1/alerts"
INTEGRATION_KEY = "stup_ik_0123456789abcdefSECRET"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
MASTER = SecretStr("watchlamp-test-master-key-0123456789")
SEALER = EnvelopeSinkSealer(MASTER)
QUEUE_ARN = "arn:aws:sqs:us-west-2:123456789012:watchlamp-test-alerts-standupless"


class Recorder:
    """Answers every request from a handler and keeps each request it saw."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        """Keep the handler.

        Args:
            handler: Answers each request.
        """
        self._handler = handler
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        """Return a mock transport over the handler.

        Returns:
            The transport.
        """

        def handle(request: httpx.Request) -> httpx.Response:
            """Record and answer one request.

            Args:
                request: The request.

            Returns:
                The handler's response.
            """
            request.read()
            self.requests.append(request)
            return self._handler(request)

        return httpx.MockTransport(handle)


def _accepted(status: str = "triggered", alert_id: str = "al_01") -> httpx.Response:
    """Build the intake's 202 answer.

    Args:
        status: The alert's status after the event.
        alert_id: Standupless's alert id.

    Returns:
        The response.
    """
    return httpx.Response(202, json={"alert_id": alert_id, "dedup_key": "org1:mon1:inc1", "status": status})


def _sink(recorder: Recorder, intake_url: str = INTAKE_URL) -> StanduplessSink:
    """Build a Standupless sink over a recorder.

    Args:
        recorder: Answers the intake's requests.
        intake_url: The intake URL.

    Returns:
        The sink.
    """
    return StanduplessSink(intake_url, lambda: NOW, recorder.transport())


def _delivery(action: AlertAction = "trigger") -> Delivery:
    """Build a Standupless delivery.

    Args:
        action: The event's action.

    Returns:
        The delivery.
    """
    return Delivery(
        sink=make_sink("standupless").sink,
        config=StanduplessSinkConfig(integration_key=SecretStr(INTEGRATION_KEY)),
        event=make_event(action),
    )


async def test_a_trigger_posts_the_contract_payload_with_the_key_as_bearer() -> None:
    """The body is the PagerDuty Events v2 shape STUP-829 accepts, and Standupless's alert id is kept."""
    recorder = Recorder(lambda _request: _accepted())

    result = await _sink(recorder).trigger(_delivery())

    assert (result.status, result.external_id) == ("delivered", "al_01")
    [request] = recorder.requests
    assert (request.method, str(request.url)) == ("POST", INTAKE_URL)
    assert request.headers["Authorization"] == f"Bearer {INTEGRATION_KEY}"
    assert json.loads(request.content) == {
        "event_action": "trigger",
        "dedup_key": "org1:mon1:inc1",
        "severity": "critical",
        "summary": "api.example.com is down",
        "source": "watchlamp",
        "timestamp": "2026-12-09T07:04:24.546Z",
        "links": [{"href": "https://app.watchlamp.dev/incidents/inc1", "text": "Incident"}],
        "custom_details": {"status_code": 503, "latency_ms": 1234.5, "region": "us-west-2", "confirmed": True},
    }


async def test_trigger_and_resolve_share_the_dedup_key() -> None:
    """The resolve names the same dedup key as the trigger, so Standupless closes the alert it opened."""
    recorder = Recorder(lambda request: _accepted("resolved" if b'"resolve"' in request.content else "triggered"))
    sink = _sink(recorder)

    await sink.trigger(_delivery())
    resolved = await sink.resolve(_delivery("resolve"))

    bodies = [json.loads(request.content) for request in recorder.requests]
    assert [body["event_action"] for body in bodies] == ["trigger", "resolve"]
    assert bodies[0]["dedup_key"] == bodies[1]["dedup_key"] == "org1:mon1:inc1"
    assert resolved.status == "delivered"


async def test_an_update_appends_to_the_open_alert() -> None:
    """An update is posted like any other change; the intake appends it by dedup key."""
    recorder = Recorder(lambda _request: _accepted())

    result = await _sink(recorder).update(_delivery())

    assert result.status == "delivered"
    assert len(recorder.requests) == 1


async def test_a_resolve_standupless_ignored_is_skipped() -> None:
    """A resolve for a dedup key Standupless holds no alert for is skipped, not failed."""
    recorder = Recorder(lambda _request: _accepted("ignored", ""))

    result = await _sink(recorder).resolve(_delivery("resolve"))

    assert result.status == "skipped"
    assert result.external_id is None


@pytest.mark.parametrize(("status_code", "error"), [(401, "invalid_key"), (403, "key_revoked")])
async def test_a_refused_key_disables_the_sink(status_code: int, error: str) -> None:
    """401 `invalid_key` and 403 `key_revoked` stop delivery without a retry."""
    recorder = Recorder(lambda _request: httpx.Response(status_code, json={"error": error}))

    with pytest.raises(PermanentDeliveryError) as raised:
        await _sink(recorder).trigger(_delivery())

    assert raised.value.disable_sink is True
    assert error in raised.value.detail
    assert INTEGRATION_KEY not in raised.value.detail


async def test_429_carries_its_retry_after() -> None:
    """A rate limit is retried after the wait Standupless asked for."""
    recorder = Recorder(lambda _request: httpx.Response(429, headers={"Retry-After": "42"}))

    with pytest.raises(RateLimitedError) as raised:
        await _sink(recorder).trigger(_delivery())

    assert raised.value.retry_after == 42


@pytest.mark.parametrize("status_code", [500, 502, 503, 408])
async def test_server_errors_are_transient(status_code: int) -> None:
    """A 5xx or 408 is retried and, past the receive limit, dead-lettered."""
    recorder = Recorder(lambda _request: httpx.Response(status_code))

    with pytest.raises(TransientDeliveryError) as raised:
        await _sink(recorder).trigger(_delivery())

    assert not isinstance(raised.value, RateLimitedError)


async def test_an_unreadable_success_is_transient() -> None:
    """A 2xx whose body is not the accepted shape is retried; the intake is idempotent."""
    recorder = Recorder(lambda _request: httpx.Response(202, content=b"<html>"))

    with pytest.raises(TransientDeliveryError):
        await _sink(recorder).trigger(_delivery())


async def test_other_client_errors_are_dropped_without_disabling() -> None:
    """A 422 is a refusal no retry fixes, but the key still works."""
    recorder = Recorder(lambda _request: httpx.Response(422, json={"detail": []}))

    with pytest.raises(PermanentDeliveryError) as raised:
        await _sink(recorder).trigger(_delivery())

    assert raised.value.disable_sink is False


async def test_a_network_failure_is_transient() -> None:
    """A connection error is retried."""

    def refuse(request: httpx.Request) -> httpx.Response:
        """Fail to connect.

        Args:
            request: The request.

        Raises:
            ConnectError: Always.
        """
        msg = "refused"
        raise httpx.ConnectError(msg, request=request)

    with pytest.raises(TransientDeliveryError):
        await _sink(Recorder(refuse)).trigger(_delivery())


async def test_no_intake_url_is_transient_and_sends_nothing() -> None:
    """Until the deployment names the intake, deliveries wait rather than drop."""
    recorder = Recorder(lambda _request: _accepted())

    with pytest.raises(TransientDeliveryError):
        await _sink(recorder, "").trigger(_delivery())

    assert recorder.requests == []


async def test_a_missing_key_disables_the_sink() -> None:
    """A configuration without its key cannot deliver."""
    recorder = Recorder(lambda _request: _accepted())
    delivery = Delivery(sink=make_sink("standupless").sink, config=StanduplessSinkConfig(), event=make_event())

    with pytest.raises(PermanentDeliveryError) as raised:
        await _sink(recorder).trigger(delivery)

    assert raised.value.disable_sink is True
    assert recorder.requests == []


@pytest.mark.parametrize("key", ["short", "has a space in the key value", "x" * 513])
def test_malformed_keys_are_refused(key: str) -> None:
    """A key too short, too long or with whitespace is refused at save."""
    with pytest.raises(ValidationError):
        StanduplessSinkConfig(integration_key=SecretStr(key))


def test_the_key_is_never_public() -> None:
    """The key is a sealed secret; the public part shown on reads is empty."""
    config = StanduplessSinkConfig(integration_key=SecretStr(INTEGRATION_KEY))

    assert config.public() == {}
    assert config.secret_values() == {"integration_key": INTEGRATION_KEY}
    assert INTEGRATION_KEY not in repr(config)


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


def _store(repository: AlertSinkRepository) -> StoredSink:
    """Store a Standupless sink with its key sealed.

    Args:
        repository: The sink repository.

    Returns:
        The stored sink.
    """
    sink = make_sink("standupless", sink_id="s-stup").sink
    sealed = {
        "integration_key": SEALER.seal(
            "standupless", org_id=ORG, sink_id=sink.sink_id, field="integration_key", value=INTEGRATION_KEY
        )
    }
    stored = StoredSink(sink=sink.model_copy(update={"secrets_set": ("integration_key",)}), sealed=sealed)
    repository.create(stored)
    return stored


def _worker(repository: AlertSinkRepository, recorder: Recorder) -> AlertWorker:
    """Build a worker whose Standupless calls go to the recorder.

    Args:
        repository: The sink repository.
        recorder: Answers the intake's requests.

    Returns:
        The worker.
    """
    return AlertWorker(
        repository=repository,
        sealer=SEALER,
        registry=SinkRegistry(discover_plugins()),
        dependencies=SinkDependencies(
            email_sender=FakeEmailSender(),
            clock=lambda: NOW,
            standupless_alerts_url=INTAKE_URL,
            http_transport=recorder.transport(),
        ),
        visibility=RecordingVisibility(),
    )


def _batch(stored: StoredSink, kind: DeliveryKind = "trigger") -> SqsEvent:
    """Build an SQS batch of one message for the sink.

    Args:
        stored: The sink.
        kind: The change.

    Returns:
        The batch.
    """
    message = AlertMessage(
        org_id=ORG,
        sink_id=stored.sink.sink_id,
        sink_type="standupless",
        kind=kind,
        incident_id="inc-1",
        event=make_event("resolve" if kind == "resolve" else "trigger"),
    )
    record: SqsRecord = {
        "messageId": "m-1",
        "receiptHandle": "rh-1",
        "body": message.model_dump_json(),
        "eventSourceARN": QUEUE_ARN,
    }
    return {"Records": [record]}


async def test_the_worker_delivers_and_records_standuplesss_alert_id(repository: AlertSinkRepository) -> None:
    """The sealed key is opened for delivery and the alert id lands on the incident's record."""
    stored = _store(repository)
    recorder = Recorder(lambda _request: _accepted())

    response = await _worker(repository, recorder).handle(_batch(stored))

    assert response == {"batchItemFailures": []}
    assert recorder.requests[0].headers["Authorization"] == f"Bearer {INTEGRATION_KEY}"
    record = repository.delivery(ORG, "inc-1", "s-stup", "trigger")
    assert record is not None
    assert (record.status, record.external_id) == ("delivered", "al_01")


async def test_the_worker_disables_the_sink_on_a_revoked_key(repository: AlertSinkRepository) -> None:
    """A 403 `key_revoked` turns the sink off and records why, with no retry."""
    stored = _store(repository)
    recorder = Recorder(lambda _request: httpx.Response(403, json={"error": "key_revoked"}))

    response = await _worker(repository, recorder).handle(_batch(stored))

    assert response == {"batchItemFailures": []}
    found = repository.find(ORG, "s-stup")
    assert found is not None
    assert found.sink.enabled is False
    assert "key_revoked" in (found.sink.disabled_reason or "")


async def test_the_worker_retries_a_5xx(repository: AlertSinkRepository) -> None:
    """A 5xx leaves the record on the queue for the retry schedule."""
    stored = _store(repository)
    worker = _worker(repository, Recorder(lambda _request: httpx.Response(503)))

    with pytest.raises(RetryLaterError):
        await worker.deliver(AlertMessage.model_validate_json(_batch(stored)["Records"][0]["body"]))

    record = repository.delivery(ORG, "inc-1", "s-stup", "trigger")
    assert record is not None
    assert record.status == "retrying"


@pytest.mark.parametrize("status_code", [202, 401, 429, 503])
async def test_the_key_is_never_logged_or_recorded(
    repository: AlertSinkRepository, service_logs: io.StringIO, status_code: int
) -> None:
    """No log line, httpx's included, and no delivery record carries the integration key."""
    stored = _store(repository)
    answer = _accepted() if status_code == 202 else httpx.Response(status_code, json={"error": "invalid_key"})
    worker = _worker(repository, Recorder(lambda _request: answer))

    await worker.handle(_batch(stored))

    record = repository.delivery(ORG, "inc-1", "s-stup", "trigger")
    assert record is not None
    logged = service_logs.getvalue()
    assert "alert delivery" in logged
    assert INTEGRATION_KEY not in logged
    assert INTEGRATION_KEY not in (record.detail or "")
