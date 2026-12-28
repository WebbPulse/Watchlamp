"""The incident engine through its public interface, against the mocked table."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import boto3
import httpx
import pytest

from app.domains.alerts.dispatcher import AlertMessage
from app.domains.alerts.repository import alert_sink_repository
from app.domains.checks.events import CheckEvents
from app.domains.checks.models import CheckConfig, CheckResult, Outcome, Timings
from app.domains.checks.probe import Prober
from app.domains.checks.results import ResultQuery, ResultRepository
from app.domains.incidents.dispatch import InMemoryDispatcher
from app.domains.incidents.engine import (
    EngineConflictError,
    IncidentEngine,
    MonitoredCheck,
    ProberConfirmer,
    incident_engine,
    release_open_incident,
)
from app.domains.incidents.events import IncidentEvents
from app.domains.incidents.listing import IncidentFilter
from app.domains.incidents.models import (
    MonitorState,
    NoOp,
    OpenIncident,
    OpenIncidentRecord,
    RequestConfirmation,
    ResolveIncident,
)
from app.domains.incidents.records import IncidentUpdate
from app.domains.incidents.repository import IncidentConflictError, IncidentRepository
from app.domains.maintenance.models import MaintenanceWindow
from app.domains.maintenance.repository import maintenance_repository
from app.domains.statuspages.rollups import RollupRepository
from app.domains.statuspages.uptime import DailyRollup
from app.events import InMemoryEventPublisher, PublishedEvent
from app.settings import Settings, get_settings
from tests.domains.alerts.fakes import make_sink
from tests.domains.checks.fakes import FakeResolver

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from mypy_boto3_dynamodb.service_resource import Table
    from mypy_boto3_sqs import SQSClient

    from app.domains.checks.results import StoredCheckResult
    from app.domains.checks.ssrf import VettedTarget
    from app.domains.incidents.engine import ResultRecorder
    from app.domains.incidents.listing import IncidentState

pytestmark = pytest.mark.anyio

ORG = "org-a"
OTHER_ORG = "org-b"
MONITOR = "mon-1"
PRIMARY = "us-west-2"
SECONDARY = "us-east-1"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CHECK = CheckConfig.model_validate({"url": "https://example.com/"})


@pytest.fixture
def anyio_backend() -> str:
    """Run the async tests on asyncio only, the runtime the Lambda uses.

    Returns:
        The AnyIO backend name.
    """
    return "asyncio"


def at(minute: int) -> datetime:
    """Return a timestamp `minute` minutes after T0.

    Args:
        minute: Minutes after T0.

    Returns:
        The timestamp.
    """
    return T0 + timedelta(minutes=minute)


def result(outcome: Outcome, minute: int, *, region: str = PRIMARY, seconds: int = 0) -> CheckResult:
    """Build a check result.

    Args:
        outcome: The check's outcome.
        minute: Minutes after T0 it ran.
        region: The region it ran from.
        seconds: Extra seconds after the minute.

    Returns:
        The result.
    """
    return CheckResult(
        outcome=outcome,
        status_code=200 if outcome != "down" else 503,
        latency_ms=12.0,
        timings=Timings(),
        error_kind=None if outcome != "down" else "status_mismatch",
        error_detail=None,
        final_url="https://example.com/",
        region=region,
        checked_at=at(minute) + timedelta(seconds=seconds),
    )


def target(threshold: int = 2, *, org_id: str = ORG, monitor_id: str = MONITOR) -> MonitoredCheck:
    """Build the monitor a shard checks.

    Args:
        threshold: Its consecutive-failure threshold.
        org_id: The owning org.
        monitor_id: The monitor.

    Returns:
        The monitored check.
    """
    return MonitoredCheck(org_id=org_id, monitor_id=monitor_id, threshold=threshold, check=CHECK)


class ScriptedConfirmer:
    """Answers each confirmation request from the second region with a set outcome.

    Attributes:
        outcome: The outcome the next confirmations report, or None to answer later.
        requests: The confirmation requests received.
    """

    def __init__(self, outcome: Outcome | None = "down") -> None:
        """Answer with an outcome.

        Args:
            outcome: The outcome to report, or None to answer later.
        """
        self.outcome: Outcome | None = outcome
        self.requests: list[RequestConfirmation] = []

    async def confirm(self, target: MonitoredCheck, request: RequestConfirmation) -> CheckResult | None:
        """Answer a confirmation request.

        Args:
            target: The monitor whose check failed.
            request: The request.

        Returns:
            A result a few seconds after the failure, or None.
        """
        del target
        self.requests.append(request)
        if self.outcome is None:
            return None
        return result(self.outcome, 0, region=SECONDARY).model_copy(
            update={"checked_at": request.observed_at + timedelta(seconds=5)},
        )


class Windows:
    """Maintenance windows held in memory, counting reads.

    Attributes:
        windows: The windows.
        reads: The orgs read, in order.
    """

    def __init__(self, windows: Sequence[MaintenanceWindow] = ()) -> None:
        """Hold windows.

        Args:
            windows: The windows.
        """
        self.windows = list(windows)
        self.reads: list[str] = []

    def all_for(self, org_id: str) -> list[MaintenanceWindow]:
        """Read one org's windows.

        Args:
            org_id: The org.

        Returns:
            Its windows.
        """
        self.reads.append(org_id)
        return [window for window in self.windows if window.org_id == org_id]


class ScriptedShard:
    """A primary-region prober that answers a shard from a script."""

    def __init__(self, results: Sequence[CheckResult]) -> None:
        """Script the shard's results.

        Args:
            results: One result per check.
        """
        self.results = list(results)
        self.configs: list[CheckConfig] = []

    async def run_shard(self, configs: Sequence[CheckConfig]) -> list[CheckResult]:
        """Answer the shard.

        Args:
            configs: The checks.

        Returns:
            The scripted results.
        """
        self.configs = list(configs)
        return self.results


class RacingRepository(IncidentRepository):
    """A repository where another writer lands the same transaction first, once."""

    raced = False

    def commit(self, actions: Sequence[dict[str, Any]]) -> None:
        """Let the other writer win the first commit, then commit normally.

        Args:
            actions: The actions.
        """
        if not self.raced:
            self.raced = True
            super().commit(actions)
        super().commit(actions)


class AlwaysConflictingRepository(IncidentRepository):
    """A repository whose every commit loses a race."""

    def commit(self, actions: Sequence[dict[str, Any]]) -> None:
        """Lose the race.

        Args:
            actions: The actions.

        Raises:
            IncidentConflictError: Always.
        """
        del actions
        raise IncidentConflictError


def window(start: int, end: int) -> MaintenanceWindow:
    """Build a window over the monitor from `start` to `end` minutes after T0.

    Args:
        start: Minutes after T0 it opens.
        end: Minutes after T0 it closes.

    Returns:
        The window.
    """
    return MaintenanceWindow(
        maintenance_id="mnt-1",
        org_id=ORG,
        title="Database upgrade",
        description="",
        starts_at=at(start),
        ends_at=at(end),
        components=(MONITOR,),
        version=1,
        created_at=T0,
        updated_at=T0,
    )


@pytest.fixture
def repository(table: Table) -> IncidentRepository:
    """Return the incident repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    settings = get_settings()
    return IncidentRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


@pytest.fixture
def dispatcher() -> InMemoryDispatcher:
    """Return a dispatcher that records what it is given.

    Returns:
        The dispatcher.
    """
    return InMemoryDispatcher()


@pytest.fixture
def confirmer() -> ScriptedConfirmer:
    """Return a confirmer that confirms every failure.

    Returns:
        The confirmer.
    """
    return ScriptedConfirmer()


@pytest.fixture
def engine(
    repository: IncidentRepository, confirmer: ScriptedConfirmer, dispatcher: InMemoryDispatcher
) -> IncidentEngine:
    """Return an engine over the mocked table with no maintenance windows.

    Args:
        repository: The incident repository.
        confirmer: The scripted confirmer.
        dispatcher: The recording dispatcher.

    Returns:
        The engine.
    """
    return IncidentEngine(repository, Windows(), confirmer, dispatcher)


async def feed(engine: IncidentEngine, outcomes: Sequence[Outcome], *, threshold: int = 2, start: int = 0) -> None:
    """Feed one primary result per minute.

    Args:
        engine: The engine.
        outcomes: The outcomes, one per minute.
        threshold: The monitor's threshold.
        start: The minute of the first result.
    """
    for offset, outcome in enumerate(outcomes):
        await engine.observe(target(threshold), result(outcome, start + offset), is_confirmation=False)


def failures(count: int) -> list[Outcome]:
    """Return a run of failing outcomes.

    Args:
        count: How many.

    Returns:
        The outcomes.
    """
    return ["down" for _ in range(count)]


def opened(dispatcher: InMemoryDispatcher) -> list[OpenIncident]:
    """Return the openings dispatched so far.

    Args:
        dispatcher: The recording dispatcher.

    Returns:
        The openings, in order.
    """
    return [change.effect for change in dispatcher.sent if isinstance(change.effect, OpenIncident)]


def resolved(dispatcher: InMemoryDispatcher) -> list[ResolveIncident]:
    """Return the resolutions dispatched so far.

    Args:
        dispatcher: The recording dispatcher.

    Returns:
        The resolutions, in order.
    """
    return [change.effect for change in dispatcher.sent if isinstance(change.effect, ResolveIncident)]


async def test_incident_opens_after_two_confirmed_failures(
    engine: IncidentEngine, repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """The first failure is confirmed and counted, the second reaches the default threshold."""
    await feed(engine, ["down"])
    assert dispatcher.sent == []

    await feed(engine, ["down"], start=1)

    [effect] = opened(dispatcher)
    incident = repository.find(ORG, effect.incident_id)
    assert incident is not None
    assert incident.source == "monitor"
    assert incident.monitor_id == MONITOR
    assert incident.status == "investigating"
    assert incident.started_at == at(0)
    assert incident.dedup_key == f"{ORG}:{MONITOR}:{effect.incident_id}"
    assert dispatcher.sent[0].org_id == ORG
    assert dispatcher.sent[0].monitor_id == MONITOR
    stored = repository.monitor_state(ORG, MONITOR)
    assert stored.state.open_incident is not None
    assert stored.state.open_incident.incident_id == effect.incident_id


async def test_the_org_list_follows_an_incident_the_checks_open_and_resolve(
    engine: IncidentEngine, repository: IncidentRepository
) -> None:
    """The engine's own writes move an incident through the open and resolved lists."""

    def listed(state: IncidentState) -> list[str]:
        """Return the ids in one of the org's lists.

        Args:
            state: Which list.

        Returns:
            The incident ids, latest first.
        """
        page = repository.listed(ORG, IncidentFilter(state=state), limit=10, after=None)
        return [incident.incident_id for incident in page.incidents]

    assert listed("open") == []

    await feed(engine, ["down", "down"])
    [incident_id] = listed("open")
    assert listed("resolved") == []

    await feed(engine, ["up", "up"], start=2)
    assert listed("open") == []
    assert listed("resolved") == [incident_id]


@pytest.mark.parametrize(("threshold", "failures_to_open"), [(1, 1), (3, 3), (5, 5)])
async def test_the_monitor_threshold_decides_when_it_opens(
    engine: IncidentEngine, dispatcher: InMemoryDispatcher, threshold: int, failures_to_open: int
) -> None:
    """An incident opens on exactly the threshold-th consecutive confirmed failure."""
    await feed(engine, failures(failures_to_open - 1), threshold=threshold)
    assert opened(dispatcher) == []

    await feed(engine, ["down"], threshold=threshold, start=failures_to_open - 1)

    assert len(opened(dispatcher)) == 1


async def test_an_unconfirmed_failure_never_opens(
    engine: IncidentEngine,
    repository: IncidentRepository,
    confirmer: ScriptedConfirmer,
    dispatcher: InMemoryDispatcher,
) -> None:
    """When the second region keeps passing, primary failures never become an incident."""
    confirmer.outcome = "up"

    await feed(engine, failures(6))

    assert dispatcher.sent == []
    assert len(confirmer.requests) == 6
    incidents, _ = repository.listed(ORG, IncidentFilter(), limit=10, after=None)
    assert incidents == []


async def test_a_redelivered_result_opens_nothing_more(
    engine: IncidentEngine, repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """Feeding the opening result again is dropped as a duplicate."""
    await feed(engine, ["down", "down"])
    again = await engine.observe(target(), result("down", 1), is_confirmation=False)

    assert again.effects == (NoOp(reason="duplicate"),)
    assert len(opened(dispatcher)) == 1
    incidents, _ = repository.listed(ORG, IncidentFilter(), limit=10, after=None)
    assert len(incidents) == 1


async def test_a_lost_race_retries_and_opens_one_incident(
    repository: IncidentRepository, confirmer: ScriptedConfirmer, dispatcher: InMemoryDispatcher
) -> None:
    """When a concurrent writer stores the same opening first, the retry sees a duplicate."""
    settings = get_settings()
    racing = RacingRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
    await feed(IncidentEngine(repository, Windows(), confirmer, dispatcher), ["down"])

    outcome = await IncidentEngine(racing, Windows(), confirmer, dispatcher).observe(
        target(), result("down", 1), is_confirmation=False
    )

    assert outcome.effects == (NoOp(reason="duplicate"),)
    assert dispatcher.sent == []
    incidents, _ = repository.listed(ORG, IncidentFilter(), limit=10, after=None)
    assert len(incidents) == 1


async def test_a_state_that_keeps_changing_gives_up(confirmer: ScriptedConfirmer, table: Table) -> None:
    """Every attempt losing its race raises rather than looping forever."""
    _ = table
    settings = get_settings()
    conflicted = AlwaysConflictingRepository(
        prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url
    )
    engine = IncidentEngine(conflicted, Windows(), confirmer)

    with pytest.raises(EngineConflictError):
        await engine.observe(target(), result("down", 0), is_confirmation=False)


async def test_one_success_resolves_the_incident(
    engine: IncidentEngine, repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """The next passing primary check resolves the incident with the same dedup key."""
    await feed(engine, ["down", "down", "up"])

    [opening] = opened(dispatcher)
    [resolution] = resolved(dispatcher)
    assert resolution.incident_id == opening.incident_id
    assert resolution.dedup_key == opening.dedup_key
    incident = repository.find(ORG, opening.incident_id)
    assert incident is not None
    assert incident.status == "resolved"
    assert incident.resolved_at == at(2)
    assert incident.version == 2
    updates, _ = repository.updates_page(ORG, opening.incident_id, limit=10, after=None)
    assert [update.status for update in updates] == ["resolved", "investigating"]
    assert repository.monitor_state(ORG, MONITOR).state.open_incident is None


async def test_a_flap_reopens_a_new_incident(
    engine: IncidentEngine, repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """Failing again after a resolve opens a second incident with its own id and dedup key."""
    await feed(engine, ["down", "down", "up", "down", "down"])

    first, second = opened(dispatcher)
    assert first.incident_id != second.incident_id
    assert first.dedup_key != second.dedup_key
    assert second.started_at == at(3)
    incidents, _ = repository.listed(ORG, IncidentFilter(), limit=10, after=None)
    assert sorted(incident.status for incident in incidents) == ["investigating", "resolved"]


async def test_maintenance_holds_back_the_opening_until_it_ends(
    repository: IncidentRepository, confirmer: ScriptedConfirmer, dispatcher: InMemoryDispatcher
) -> None:
    """Failures inside a window open and dispatch nothing; the first one after it opens."""
    engine = IncidentEngine(repository, Windows([window(0, 5)]), confirmer, dispatcher)

    await feed(engine, failures(5))

    assert dispatcher.sent == []
    assert repository.monitor_state(ORG, MONITOR).state.confirmed_down == 5

    await feed(engine, ["down"], start=5)

    [effect] = opened(dispatcher)
    assert effect.started_at == at(0)


async def test_a_healthy_monitor_writes_nothing(engine: IncidentEngine, repository: IncidentRepository) -> None:
    """A steady passing check changes nothing worth storing, so no state item is written."""
    await feed(engine, ["up", "up", "up"])

    assert repository.monitor_state(ORG, MONITOR).version == 0

    await feed(engine, ["degraded", "degraded"], start=3)

    assert repository.monitor_state(ORG, MONITOR).version == 1


async def test_a_confirmation_that_arrives_later_is_applied_through_observe(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """A deferred confirmer leaves the monitor failing until its result is observed."""
    engine = IncidentEngine(repository, Windows(), ScriptedConfirmer(None), dispatcher)
    await feed(engine, ["down"])
    assert repository.monitor_state(ORG, MONITOR).state.health == "failing"

    await engine.observe(target(threshold=1), result("down", 0, region=SECONDARY, seconds=5), is_confirmation=True)

    assert repository.monitor_state(ORG, MONITOR).state.health == "down"
    assert len(opened(dispatcher)) == 1


async def test_recovery_after_a_manual_resolve_dispatches_nothing(
    engine: IncidentEngine, repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """If a person resolved the incident first, the engine clears its state without re-resolving."""
    await feed(engine, ["down", "down"])
    [opening] = opened(dispatcher)
    incident = repository.find(ORG, opening.incident_id)
    assert incident is not None
    closed = incident.model_copy(update={"status": "resolved", "resolved_at": at(2), "version": 2})
    by_hand = IncidentUpdate(
        update_id="01MANUAL",
        incident_id=opening.incident_id,
        org_id=ORG,
        status="resolved",
        body="Fixed by hand.",
        posted_at=at(2),
    )
    repository.commit(repository.post_actions(closed, by_hand, expected_version=1))

    await feed(engine, ["up"], start=3)

    assert resolved(dispatcher) == []
    assert repository.monitor_state(ORG, MONITOR).state.open_incident is None


async def test_run_shard_applies_each_result_and_reads_windows_once_per_org(
    repository: IncidentRepository, confirmer: ScriptedConfirmer, dispatcher: InMemoryDispatcher
) -> None:
    """A shard's results go to their own monitors, with one window read per org."""
    windows = Windows()
    engine = IncidentEngine(repository, windows, confirmer, dispatcher)
    targets = [
        target(threshold=1, monitor_id="mon-1"),
        target(threshold=1, monitor_id="mon-2"),
        target(threshold=1, org_id=OTHER_ORG, monitor_id="mon-3"),
    ]
    shard = ScriptedShard([result("down", 0), result("up", 0), result("down", 0)])

    transitions = await engine.run_shard(shard, targets)

    assert shard.configs == [CHECK, CHECK, CHECK]
    assert [type(effect).__name__ for transition in transitions for effect in transition.effects] == [
        "RequestConfirmation",
        "NoOp",
        "RequestConfirmation",
    ]
    assert sorted((change.org_id, change.monitor_id) for change in dispatcher.sent) == [
        (ORG, "mon-1"),
        (OTHER_ORG, "mon-3"),
    ]
    assert windows.reads == [ORG, OTHER_ORG]


async def test_the_prober_confirmer_reruns_the_check_from_its_region() -> None:
    """The in-process confirmer runs the failing check on the second region's prober."""

    def failing(target: VettedTarget) -> httpx.AsyncBaseTransport:
        """Serve every request with a 503.

        Args:
            target: The vetted target.

        Returns:
            The transport.
        """
        del target
        return httpx.MockTransport(lambda _request: httpx.Response(503))

    prober = Prober(
        region=SECONDARY, resolver=FakeResolver({"example.com": [["93.184.216.34"]]}), transport_factory=failing
    )
    request = RequestConfirmation(monitor_id=MONITOR, failed_region=PRIMARY, observed_at=T0)

    confirmation = await ProberConfirmer(prober).confirm(target(), request)

    assert confirmation is not None
    assert confirmation.outcome == "down"
    assert confirmation.region == SECONDARY


def test_release_clears_only_the_incident_it_names() -> None:
    """Releasing resets a monitor holding that incident, and ignores any other incident."""
    record = OpenIncidentRecord(
        incident_id="inc-1", dedup_key=f"{ORG}:{MONITOR}:inc-1", severity="critical", started_at=T0
    )
    state = MonitorState(
        org_id=ORG, monitor_id=MONITOR, health="down", confirmed_down=4, failing_since=T0, open_incident=record
    )

    assert release_open_incident(state, "inc-2") is None
    released = release_open_incident(state, "inc-1")
    assert released is not None
    assert released.open_incident is None
    assert released.health == "up"
    assert released.confirmed_down == 0
    assert released.failing_since is None


@pytest.fixture
def sqs(table: Table) -> SQSClient:
    """Return an SQS client in the same mocked AWS as the table.

    Args:
        table: The created single table, which starts the mock.

    Returns:
        The client.
    """
    _ = table
    client: SQSClient = boto3.client("sqs")
    return client


@pytest.fixture
def alert_settings(sqs: SQSClient) -> Settings:
    """Create an email and a webhook alert queue and return settings naming them.

    Args:
        sqs: The mocked SQS client.

    Returns:
        The settings, with every other value from the test environment.
    """
    urls = {
        kind: sqs.create_queue(QueueName=f"watchlamp-test-alerts-{kind}")["QueueUrl"] for kind in ("email", "webhook")
    }
    return Settings(alert_queue_urls=urls)


def queued(sqs: SQSClient, queue_url: str) -> list[AlertMessage]:
    """Drain every message waiting on a queue.

    Args:
        sqs: The mocked SQS client.
        queue_url: The queue.

    Returns:
        The messages, parsed, in the order they were sent.
    """
    messages: list[AlertMessage] = []
    while batch := sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=10).get("Messages", []):
        for message in batch:
            messages.append(AlertMessage.model_validate_json(message.get("Body", "")))
            sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=message.get("ReceiptHandle", ""))
    return messages


async def test_the_wired_engine_enqueues_one_trigger_and_one_resolve_per_enabled_sink(
    sqs: SQSClient, alert_settings: Settings
) -> None:
    """A detected outage and its recovery reach every enabled sink once each, keyed alike."""
    sinks = alert_sink_repository(alert_settings)
    sinks.create(make_sink("email", sink_id="s-email"))
    sinks.create(make_sink("webhook", sink_id="s-hook"))
    sinks.create(make_sink("webhook", sink_id="s-off", enabled=False))
    engine = incident_engine(alert_settings, ScriptedConfirmer())

    await feed(engine, [*failures(2), "up"])

    by_queue = {kind: queued(sqs, url) for kind, url in alert_settings.alert_queue_urls.items()}
    assert {kind: [(m.sink_id, m.kind) for m in sent] for kind, sent in by_queue.items()} == {
        "email": [("s-email", "trigger"), ("s-email", "resolve")],
        "webhook": [("s-hook", "trigger"), ("s-hook", "resolve")],
    }
    for trigger, resolve in by_queue.values():
        assert trigger.org_id == ORG
        assert trigger.event.monitor_id == MONITOR
        assert trigger.event.action == "trigger"
        assert resolve.event.action == "resolve"
        assert resolve.incident_id == trigger.incident_id
        assert resolve.event.dedup_key == trigger.event.dedup_key == f"{ORG}:{MONITOR}:{trigger.incident_id}"


async def test_the_wired_engine_alerts_nobody_while_maintenance_covers_the_monitor(
    sqs: SQSClient, alert_settings: Settings
) -> None:
    """Failures inside a stored window enqueue nothing; the first one after it alerts."""
    alert_sink_repository(alert_settings).create(make_sink("webhook", sink_id="s-hook"))
    maintenance_repository(alert_settings).create(window(0, 5))
    engine = incident_engine(alert_settings, ScriptedConfirmer())
    webhook_queue = alert_settings.alert_queue_urls["webhook"]

    await feed(engine, failures(5))

    assert queued(sqs, webhook_queue) == []

    await feed(engine, ["down"], start=5)

    [trigger] = queued(sqs, webhook_queue)
    assert trigger.kind == "trigger"
    assert trigger.event.occurred_at == at(0)


@pytest.fixture
def rollups(table: Table) -> RollupRepository:
    """Return the rollup repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    settings = get_settings()
    return RollupRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def counted(rollups: RollupRepository) -> list[DailyRollup]:
    """Return the monitor's rollups for the test day.

    Args:
        rollups: The rollup repository.

    Returns:
        The rollups stored for the day of `T0`.
    """
    return rollups.history(ORG, MONITOR, T0.date(), days=1)


async def test_every_primary_check_is_counted_on_the_daily_rollup(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher, rollups: RollupRepository
) -> None:
    """Healthy checks write no state, yet each one is counted, and confirmed failures count as failures."""
    engine = IncidentEngine(repository, Windows(), ScriptedConfirmer(), dispatcher, rollups)

    await feed(engine, ["up", "up", "degraded", "down", "down"])

    assert counted(rollups) == [DailyRollup(day=T0.date(), checks=5, failures=2)]


async def test_a_failure_the_second_region_contradicts_counts_as_a_pass(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher, rollups: RollupRepository
) -> None:
    """A primary failure the confirmer sees passing is counted once, and not as a failure."""
    engine = IncidentEngine(repository, Windows(), ScriptedConfirmer("up"), dispatcher, rollups)

    await feed(engine, ["down", "down"])

    assert counted(rollups) == [DailyRollup(day=T0.date(), checks=2, failures=0)]


async def test_checks_inside_maintenance_are_not_counted(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher, rollups: RollupRepository
) -> None:
    """A window keeps its checks out of the uptime figures."""
    engine = IncidentEngine(repository, Windows([window(0, 3)]), ScriptedConfirmer(), dispatcher, rollups)

    await feed(engine, ["down", "down", "down", "up"])

    assert counted(rollups) == [DailyRollup(day=T0.date(), checks=1, failures=0)]


async def test_only_a_check_that_got_a_response_counts_a_response_time(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher, rollups: RollupRepository
) -> None:
    """An error response has a response time, and a timeout does not."""
    engine = IncidentEngine(repository, Windows(), ScriptedConfirmer(), dispatcher, rollups)
    timeout = result("down", 2).model_copy(
        update={"status_code": None, "error_kind": "timeout", "latency_ms": 10_000.0}
    )

    for check in (result("up", 0), result("down", 1), timeout):
        await engine.observe(target(), check, is_confirmation=False)

    [day] = rollups.performance(ORG, MONITOR, T0.date(), days=1)
    assert (day.rollup.checks, day.rollup.failures) == (3, 2)
    assert day.response_times.samples == 2


class BrokenRollups:
    """A rollup store whose every write fails."""

    def record(
        self,
        org_id: str,
        monitor_id: str,
        checked_at: datetime,
        *,
        failed: bool,
        latency_ms: float | None = None,
    ) -> None:
        """Fail to count a check.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            checked_at: When the check ran.
            failed: Whether it counts as a failure.
            latency_ms: Its response time.

        Raises:
            RuntimeError: Always.
        """
        del org_id, monitor_id, checked_at, failed, latency_ms
        msg = "throttled"
        raise RuntimeError(msg)


async def test_a_lost_count_never_stops_the_incident(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """A rollup write that fails is logged, and the outage still opens its incident."""
    engine = IncidentEngine(repository, Windows(), ScriptedConfirmer(), dispatcher, BrokenRollups())

    await feed(engine, failures(2))

    assert len(opened(dispatcher)) == 1


class RefusingPublisher:
    """A bus publisher whose every put fails."""

    def publish(self, detail_type: str, detail: Mapping[str, object]) -> None:
        """Fail to publish.

        Args:
            detail_type: The event's `detail-type`.
            detail: The event's `detail`.

        Raises:
            RuntimeError: Always.
        """
        del detail_type, detail
        msg = "throttled"
        raise RuntimeError(msg)


async def test_an_opening_and_its_resolution_are_published_to_the_bus(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """Each stored change puts one event naming the org and the monitor, for the status renderer."""
    bus = InMemoryEventPublisher()
    engine = IncidentEngine(repository, Windows(), ScriptedConfirmer(), dispatcher, events=IncidentEvents(bus))

    await feed(engine, ["down", "down", "up", "up"])

    [opening] = opened(dispatcher)
    detail = {"org_id": ORG, "monitor_id": MONITOR, "monitor_ids": [MONITOR], "incident_id": opening.incident_id}
    assert bus.published == [
        PublishedEvent(detail_type="incident.opened", detail={**detail, "status": "investigating"}),
        PublishedEvent(detail_type="incident.resolved", detail={**detail, "status": "resolved"}),
    ]


async def test_a_refused_publish_never_stops_the_incident(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """A bus failure is logged, and the incident still opens, alerts and resolves."""
    engine = IncidentEngine(
        repository, Windows(), ScriptedConfirmer(), dispatcher, events=IncidentEvents(RefusingPublisher())
    )

    await feed(engine, ["down", "down", "up"])

    assert len(opened(dispatcher)) == 1
    assert len(resolved(dispatcher)) == 1


@pytest.fixture
def results(table: Table) -> ResultRepository:
    """Return the result repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    settings = get_settings()
    return ResultRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def checked(
    repository: IncidentRepository,
    results: ResultRecorder,
    bus: InMemoryEventPublisher,
    confirmer: ScriptedConfirmer | None = None,
) -> IncidentEngine:
    """Return an engine that stores results and publishes check events.

    Args:
        repository: The incident repository.
        results: Where results are stored.
        bus: Where events are published.
        confirmer: The confirmer; one that confirms every failure when None.

    Returns:
        The engine.
    """
    return IncidentEngine(
        repository,
        Windows(),
        confirmer if confirmer is not None else ScriptedConfirmer(),
        results=results,
        checks=CheckEvents(bus),
    )


def details(bus: InMemoryEventPublisher, detail_type: str) -> list[Mapping[str, object]]:
    """Return the details of one type of event, in order.

    Args:
        bus: The recording bus.
        detail_type: The event type.

    Returns:
        The details.
    """
    return [event.detail for event in bus.published if event.detail_type == detail_type]


def health_moves(bus: InMemoryEventPublisher) -> list[tuple[object, object]]:
    """Return each published state change as its health before and after.

    Args:
        bus: The recording bus.

    Returns:
        The moves, in order.
    """
    return [(detail["previous_health"], detail["health"]) for detail in details(bus, "check.state_changed")]


class BrokenResults:
    """A result store whose every write fails."""

    def record(self, org_id: str, stored: StoredCheckResult) -> bool:
        """Fail the write.

        Args:
            org_id: The org.
            stored: The result.

        Raises:
            RuntimeError: Always.
        """
        del org_id, stored
        msg = "throttled"
        raise RuntimeError(msg)


async def test_every_result_is_stored_and_published_newest_first(
    repository: IncidentRepository, results: ResultRepository
) -> None:
    """Primary results and the confirmation they asked for are each stored and published once."""
    bus = InMemoryEventPublisher()

    await feed(checked(repository, results, bus), ["up", "down"])

    page, _ = results.page(ORG, MONITOR, ResultQuery(), limit=10, start_key=None)
    assert [(entry.result.checked_at, entry.is_confirmation) for entry in page] == [
        (at(1) + timedelta(seconds=5), True),
        (at(1), False),
        (at(0), False),
    ]
    assert [(detail["checked_at"], detail["is_confirmation"]) for detail in details(bus, "check.completed")] == [
        (at(0).isoformat(), False),
        (at(1).isoformat(), False),
        ((at(1) + timedelta(seconds=5)).isoformat(), True),
    ]


async def test_an_outage_publishes_one_event_per_state_change(
    repository: IncidentRepository, results: ResultRepository
) -> None:
    """Each move of the monitor's health is published once, and steady checks publish none."""
    bus = InMemoryEventPublisher()

    await feed(checked(repository, results, bus), ["up", "down", "down", "down", "up", "up"])

    assert health_moves(bus) == [("up", "failing"), ("failing", "down"), ("down", "up")]


async def test_redelivered_results_publish_nothing_again(
    repository: IncidentRepository, results: ResultRepository
) -> None:
    """Applying every result of an outage a second time adds no event of either kind."""
    bus = InMemoryEventPublisher()
    engine = checked(repository, results, bus)
    outcomes: list[Outcome] = ["up", "down", "down", "up"]
    await feed(engine, outcomes)
    published = list(bus.published)

    await feed(engine, outcomes)

    assert bus.published == published


async def test_a_lost_race_publishes_no_state_change(table: Table, results: ResultRepository) -> None:
    """When another writer stores the transition first, only that writer's change counts."""
    _ = table
    settings = get_settings()
    racing = RacingRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
    bus = InMemoryEventPublisher()

    await checked(racing, results, bus, ScriptedConfirmer(None)).observe(
        target(), result("down", 0), is_confirmation=False
    )

    assert health_moves(bus) == []
    assert len(details(bus, "check.completed")) == 1


async def test_a_degraded_check_is_a_state_change(repository: IncidentRepository, results: ResultRepository) -> None:
    """A healthy monitor turning slow, and back, is published as two changes."""
    bus = InMemoryEventPublisher()

    await feed(checked(repository, results, bus), ["up", "degraded", "degraded", "up"])

    assert [(detail["health"], detail["degraded"]) for detail in details(bus, "check.state_changed")] == [
        ("up", True),
        ("up", False),
    ]


async def test_a_result_that_cannot_be_stored_is_still_applied_and_published(
    repository: IncidentRepository,
) -> None:
    """A failed result write is logged; the change and the result still reach the bus."""
    bus = InMemoryEventPublisher()

    await feed(checked(repository, BrokenResults(), bus), ["down"])

    assert len(details(bus, "check.completed")) == 2
    assert health_moves(bus) == [("up", "failing"), ("failing", "down")]


class LastChecks:
    """Records each last check the engine reports.

    Attributes:
        recorded: The org, monitor and result of each recording, in order.
        fail: Raise on every recording instead of keeping it.
    """

    def __init__(self, *, fail: bool = False) -> None:
        """Start with nothing recorded.

        Args:
            fail: Raise on every recording.
        """
        self.recorded: list[tuple[str, str, CheckResult]] = []
        self.fail = fail

    def record_last_check(self, org_id: str, monitor_id: str, result: CheckResult) -> bool:
        """Keep a recording, or fail it.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            result: The check.

        Returns:
            True once kept.

        Raises:
            RuntimeError: When the recorder is set to fail.
        """
        if self.fail:
            msg = "table unavailable"
            raise RuntimeError(msg)
        self.recorded.append((org_id, monitor_id, result))
        return True


async def test_each_primary_check_is_recorded_as_the_monitors_last_check(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """Every primary result is recorded on its monitor, and second-region confirmations are not."""
    last_checks = LastChecks()
    confirmer = ScriptedConfirmer("down")
    engine = IncidentEngine(repository, Windows(), confirmer, dispatcher, last_checks=last_checks)

    await feed(engine, ["up", "down", "down"])

    assert confirmer.requests
    assert [(org, monitor, item.region, item.outcome) for org, monitor, item in last_checks.recorded] == [
        (ORG, MONITOR, PRIMARY, "up"),
        (ORG, MONITOR, PRIMARY, "down"),
        (ORG, MONITOR, PRIMARY, "down"),
    ]


async def test_a_failed_last_check_stamp_still_applies_the_result(
    repository: IncidentRepository, dispatcher: InMemoryDispatcher
) -> None:
    """A recorder that raises never stops the result reaching the state machine."""
    engine = IncidentEngine(
        repository, Windows(), ScriptedConfirmer("down"), dispatcher, last_checks=LastChecks(fail=True)
    )

    await feed(engine, failures(2))

    assert repository.monitor_state(ORG, MONITOR).state.health == "down"
