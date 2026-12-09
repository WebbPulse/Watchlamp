"""The queue dispatcher: fan-out per sink, maintenance suppression, and send failures."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.domains.alerts.dispatcher import AlertMessage, QueueDispatcher, alert_dispatcher
from app.domains.incidents.dispatch import IncidentDispatch, NoopDispatcher
from app.domains.incidents.models import OpenIncident, ResolveIncident
from app.domains.maintenance.models import MaintenanceWindow
from app.settings import Settings
from tests.domains.alerts.fakes import ORG, RecordingQueue, StaticSinks, StaticWindows, make_sink

T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
EMAIL_QUEUE = "https://sqs.us-west-2.amazonaws.com/1/watchlamp-test-alerts-email"
WEBHOOK_QUEUE = "https://sqs.us-west-2.amazonaws.com/1/watchlamp-test-alerts-webhook"
QUEUES = {"email": EMAIL_QUEUE, "webhook": WEBHOOK_QUEUE}
OPENING = OpenIncident(
    incident_id="inc-1",
    dedup_key=f"{ORG}:mon-1:inc-1",
    severity="critical",
    summary="mon-1 is down",
    started_at=T0,
)
RESOLUTION = ResolveIncident(
    incident_id="inc-1",
    dedup_key=f"{ORG}:mon-1:inc-1",
    severity="critical",
    summary="mon-1 has recovered",
    started_at=T0,
    resolved_at=T0 + timedelta(minutes=5),
)
WINDOW = MaintenanceWindow(
    maintenance_id="mnt-1",
    org_id=ORG,
    title="Database upgrade",
    description="",
    starts_at=T0 - timedelta(hours=1),
    ends_at=T0 + timedelta(hours=1),
    components=("mon-1",),
    version=1,
    created_at=T0,
    updated_at=T0,
)


def _dispatcher(
    queue: RecordingQueue, *, windows: list[MaintenanceWindow] | None = None, sinks: StaticSinks | None = None
) -> QueueDispatcher:
    """Build a dispatcher over an email, a webhook, a disabled and a Linear sink.

    Args:
        queue: Records the messages.
        windows: The org's maintenance windows.
        sinks: The sinks, or None for the default set.

    Returns:
        The dispatcher, its clock pinned to T0.
    """
    default = StaticSinks(
        [
            make_sink("email", sink_id="s-email"),
            make_sink("webhook", sink_id="s-hook"),
            make_sink("webhook", sink_id="s-off", enabled=False),
            make_sink("linear", sink_id="s-linear"),
        ]
    )
    return QueueDispatcher(sinks or default, StaticWindows(windows or []), queue, QUEUES, clock=lambda: T0)


def _messages(queue: RecordingQueue) -> list[tuple[str, AlertMessage]]:
    """Parse every message sent.

    Args:
        queue: The recording queue.

    Returns:
        Each queue URL and parsed message.
    """
    return [(url, AlertMessage.model_validate_json(body)) for url, body in queue.sent]


def test_an_opening_fans_out_one_message_per_enabled_sink_with_a_queue() -> None:
    """Each enabled sink gets one message on its type's queue; disabled and queueless are skipped."""
    queue = RecordingQueue()

    _dispatcher(queue).dispatch(IncidentDispatch(org_id=ORG, monitor_id="mon-1", effect=OPENING))

    sent = _messages(queue)
    assert [(url, message.sink_id) for url, message in sent] == [(EMAIL_QUEUE, "s-email"), (WEBHOOK_QUEUE, "s-hook")]
    for _, message in sent:
        assert message.kind == "trigger"
        assert message.incident_id == "inc-1"
        assert message.event.dedup_key == OPENING.dedup_key
        assert message.event.action == "trigger"


def test_a_resolution_is_keyed_like_its_opening() -> None:
    """The resolve carries the same dedup key, so each sink pairs it with the trigger."""
    queue = RecordingQueue()

    _dispatcher(queue).dispatch(IncidentDispatch(org_id=ORG, monitor_id="mon-1", effect=RESOLUTION))

    kinds = {(message.kind, message.event.action, message.event.dedup_key) for _, message in _messages(queue)}
    assert kinds == {("resolve", "resolve", OPENING.dedup_key)}


def test_an_opening_under_maintenance_is_suppressed() -> None:
    """A monitor covered by an open window alerts nobody."""
    queue = RecordingQueue()

    _dispatcher(queue, windows=[WINDOW]).dispatch(IncidentDispatch(org_id=ORG, monitor_id="mon-1", effect=OPENING))

    assert queue.sent == []


def test_maintenance_on_another_monitor_does_not_suppress() -> None:
    """A window only holds back the monitors it names."""
    queue = RecordingQueue()
    other = OPENING.model_copy(update={"dedup_key": f"{ORG}:mon-2:inc-1"})

    _dispatcher(queue, windows=[WINDOW]).dispatch(IncidentDispatch(org_id=ORG, monitor_id="mon-2", effect=other))

    assert len(queue.sent) == 2


def test_a_resolution_under_maintenance_still_goes_out() -> None:
    """Every opening that was sent must be closed, window or not."""
    queue = RecordingQueue()

    _dispatcher(queue, windows=[WINDOW]).dispatch(IncidentDispatch(org_id=ORG, monitor_id="mon-1", effect=RESOLUTION))

    assert len(queue.sent) == 2


def test_a_manual_incident_is_never_suppressed() -> None:
    """A person declaring an incident means it, maintenance or not."""
    queue = RecordingQueue()

    _dispatcher(queue, windows=[WINDOW]).dispatch(IncidentDispatch(org_id=ORG, monitor_id=None, effect=OPENING))

    assert len(queue.sent) == 2


def test_one_failing_queue_does_not_hold_back_the_others() -> None:
    """A send failure is logged and the remaining sinks are still enqueued."""
    queue = RecordingQueue(failing={EMAIL_QUEUE})

    _dispatcher(queue).dispatch(IncidentDispatch(org_id=ORG, monitor_id="mon-1", effect=OPENING))

    assert [url for url, _ in queue.sent] == [WEBHOOK_QUEUE]


def test_no_configured_queue_means_no_dispatch() -> None:
    """Without any sink queue the dispatcher is the no-op one, so nothing reaches SQS."""
    assert isinstance(alert_dispatcher(Settings(alert_queue_urls={})), NoopDispatcher)
    assert isinstance(alert_dispatcher(Settings(alert_queue_urls=QUEUES)), QueueDispatcher)
