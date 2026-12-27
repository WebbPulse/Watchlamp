"""The check worker through its public interface, against the mocked table and queues."""

from __future__ import annotations

import asyncio
import dataclasses
import io
import json
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import boto3
import httpx
import pytest
from pydantic import SecretStr

from app.check_worker import CheckWorker, SqsSecondPassQueue, confirm
from app.domains.alerts.dispatcher import AlertMessage
from app.domains.alerts.repository import alert_sink_repository
from app.domains.checks.cost import InvocationMeter
from app.domains.checks.models import CheckConfig, CheckResult, Outcome, Timings
from app.domains.checks.probe import Prober
from app.domains.checks.results import ResultQuery, result_repository
from app.domains.incidents.engine import MonitoredCheck, incident_engine
from app.domains.maintenance.models import MaintenanceWindow
from app.domains.maintenance.repository import maintenance_repository
from app.domains.monitors.canary import CANARY_MONITOR_ID, CanaryMeter
from app.domains.monitors.repository import monitor_repository
from app.domains.monitors.secrets import monitor_header_envelope
from app.domains.monitors.shards import ScheduledShardMembership, shard_repository
from app.settings import Settings
from app.system_org import SYSTEM_ORG_ID
from tests.domains.alerts.fakes import make_sink
from tests.domains.checks.fakes import FakeResolver
from tests.domains.monitors.conftest import MASTER_KEY
from tests.domains.monitors.fakes import AUTHORIZATION, RecordingScheduler, store_monitor

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table
    from mypy_boto3_sqs import SQSClient

    from app.domains.checks.ssrf import VettedTarget
    from app.domains.incidents.models import RequestConfirmation
    from app.domains.monitors.models import IntervalSeconds, Monitor

pytestmark = pytest.mark.anyio

ORG = "org-a"
PRIMARY = "us-west-2"
SECONDARY = "us-east-1"
ENVELOPE = monitor_header_envelope(SecretStr(MASTER_KEY))


@pytest.fixture
def anyio_backend() -> str:
    """Run the async tests on asyncio only, the runtime the Lambda uses.

    Returns:
        The AnyIO backend name.
    """
    return "asyncio"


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
def settings(sqs: SQSClient) -> Settings:
    """Create the alert and second-pass queues and return settings naming them.

    Args:
        sqs: The mocked SQS client.

    Returns:
        The settings, with every other value from the test environment.
    """
    urls = {
        kind: sqs.create_queue(QueueName=f"watchlamp-test-alerts-{kind}")["QueueUrl"] for kind in ("email", "webhook")
    }
    second_pass = sqs.create_queue(QueueName="watchlamp-test-check-second-pass")["QueueUrl"]
    return Settings(alert_queue_urls=urls, check_second_pass_queue_url=second_pass, aws_region=PRIMARY)


@pytest.fixture
def scheduler() -> RecordingScheduler:
    """Return a scheduler that records which schedules exist.

    Returns:
        The scheduler.
    """
    return RecordingScheduler()


@pytest.fixture
def membership(settings: Settings, scheduler: RecordingScheduler) -> ScheduledShardMembership:
    """Return shard membership over the mocked table and the recording scheduler.

    Args:
        settings: The test settings.
        scheduler: The recording scheduler.

    Returns:
        The membership.
    """
    return ScheduledShardMembership(repository=shard_repository(settings), scheduler=scheduler)


class Site:
    """A scripted website: the status it serves, how slowly, and the requests it saw.

    Attributes:
        status: The HTTP status every request gets.
        delay_s: Seconds each response takes.
        authorizations: The Authorization header of each request.
    """

    def __init__(self, status: int, *, delay_s: float = 0.0) -> None:
        """Serve a status.

        Args:
            status: The HTTP status every request gets.
            delay_s: Seconds each response takes.
        """
        self.status = status
        self.delay_s = delay_s
        self.authorizations: list[str | None] = []

    async def respond(self, request: httpx.Request) -> httpx.Response:
        """Answer one request.

        Args:
            request: The request.

        Returns:
            The scripted response.
        """
        self.authorizations.append(request.headers.get("Authorization"))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        return httpx.Response(self.status)

    def prober(self, region: str = PRIMARY) -> Prober:
        """Return a prober whose every request reaches this site.

        Args:
            region: The region the prober reports.

        Returns:
            The prober.
        """

        def transport(target: VettedTarget) -> httpx.AsyncBaseTransport:
            """Route the request to the site.

            Args:
                target: The vetted target, unused.

            Returns:
                The transport.
            """
            del target
            return httpx.MockTransport(self.respond)

        return Prober(
            region=region, resolver=FakeResolver({"example.com": [["93.184.216.34"]]}), transport_factory=transport
        )


class SecondRegion:
    """A confirmer whose second region sees a set outcome.

    Attributes:
        outcome: What the second region sees.
        requests: The confirmation requests received.
    """

    def __init__(self, outcome: Outcome) -> None:
        """See an outcome.

        Args:
            outcome: What the second region sees.
        """
        self.outcome: Outcome = outcome
        self.requests: list[RequestConfirmation] = []

    async def confirm(self, target: MonitoredCheck, request: RequestConfirmation) -> CheckResult | None:
        """Answer a confirmation request.

        Args:
            target: The monitor whose check failed, unused.
            request: The request.

        Returns:
            The second region's result.
        """
        del target
        self.requests.append(request)
        return CheckResult(
            outcome=self.outcome,
            status_code=200 if self.outcome == "up" else 503,
            latency_ms=10.0,
            timings=Timings(),
            error_kind=None if self.outcome == "up" else "status_mismatch",
            error_detail=None,
            final_url="https://example.com/",
            region=SECONDARY,
            checked_at=datetime.now(UTC),
        )


class RecordingQueue:
    """A second-pass queue that records each shard queued.

    Attributes:
        shards: The shards queued, in order.
    """

    def __init__(self) -> None:
        """Start empty."""
        self.shards: list[str] = []

    def enqueue(self, shard_id: str) -> None:
        """Record the shard.

        Args:
            shard_id: The shard.
        """
        self.shards.append(shard_id)


def build(  # noqa: PLR0913
    settings: Settings,
    site: Site,
    second_region: SecondRegion,
    membership: ScheduledShardMembership,
    *,
    queue: RecordingQueue | None = None,
    budget_s: float = 45.0,
) -> CheckWorker:
    """Build a worker whose engine `incident_engine` wires to the test queues.

    Args:
        settings: The test settings.
        site: The site every check reaches.
        second_region: The confirmer.
        membership: The shard membership that evicts stale members.
        queue: The second-pass queue, or None for none.
        budget_s: The shard budget.

    Returns:
        The worker.
    """
    return CheckWorker(
        shards=shard_repository(settings),
        monitors=monitor_repository(settings),
        envelope=ENVELOPE,
        engine=incident_engine(settings, second_region),
        prober=site.prober(),
        evictor=membership,
        second_pass=queue,
        budget_s=budget_s,
    )


def enroll(
    settings: Settings,
    membership: ScheduledShardMembership,
    monitor_id: str,
    *,
    interval_s: IntervalSeconds = 60,
) -> Monitor:
    """Store an active monitor and join it to a shard.

    Args:
        settings: The test settings.
        membership: The shard membership.
        monitor_id: The monitor id.
        interval_s: Its check interval.

    Returns:
        The monitor as stored after joining.
    """
    repository = monitor_repository(settings)
    store_monitor(repository, ENVELOPE, org_id=ORG, monitor_id=monitor_id, interval_s=interval_s)
    stored = repository.find(ORG, monitor_id)
    assert stored is not None
    membership.join(stored.monitor)
    joined = repository.find(ORG, monitor_id)
    assert joined is not None
    return joined.monitor


def triggers(sqs: SQSClient, settings: Settings) -> dict[str, list[str]]:
    """Drain the alert queues and return the kind of each message per queue.

    Args:
        sqs: The mocked SQS client.
        settings: The settings naming the queues.

    Returns:
        Each queue's message kinds, in order.
    """
    kinds: dict[str, list[str]] = {}
    for kind, url in settings.alert_queue_urls.items():
        kinds[kind] = []
        while batch := sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", []):
            for message in batch:
                kinds[kind].append(AlertMessage.model_validate_json(message.get("Body", "")).kind)
                sqs.delete_message(QueueUrl=url, ReceiptHandle=message.get("ReceiptHandle", ""))
    return kinds


def add_sinks(settings: Settings) -> None:
    """Enable one email and one webhook sink, and leave a third disabled.

    Args:
        settings: The test settings.
    """
    sinks = alert_sink_repository(settings)
    sinks.create(make_sink("email", sink_id="s-email"))
    sinks.create(make_sink("webhook", sink_id="s-hook"))
    sinks.create(make_sink("webhook", sink_id="s-off", enabled=False))


async def test_a_failing_shard_opens_one_incident_and_alerts_each_sink_once(
    sqs: SQSClient, settings: Settings, membership: ScheduledShardMembership
) -> None:
    """A confirmed outage, checked on every tick, triggers each enabled sink exactly once."""
    add_sinks(settings)
    monitor = enroll(settings, membership, "mon-1")
    site = Site(503)
    second_region = SecondRegion("down")
    worker = build(settings, site, second_region, membership)

    for _ in range(4):
        await worker.handle({"shard_id": monitor.shard_id or ""})

    assert triggers(sqs, settings) == {"email": ["trigger"], "webhook": ["trigger"]}
    assert len(second_region.requests) == 1
    assert site.authorizations == [AUTHORIZATION] * 4


async def test_maintenance_suppresses_the_alerts(
    sqs: SQSClient, settings: Settings, membership: ScheduledShardMembership
) -> None:
    """Failures inside a maintenance window over the monitor alert nobody."""
    add_sinks(settings)
    monitor = enroll(settings, membership, "mon-1")
    now = datetime.now(UTC)
    maintenance_repository(settings).create(
        MaintenanceWindow(
            maintenance_id="mnt-1",
            org_id=ORG,
            title="Database upgrade",
            description="",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
            components=("mon-1",),
            version=1,
            created_at=now,
            updated_at=now,
        )
    )
    worker = build(settings, Site(503), SecondRegion("down"), membership)

    for _ in range(4):
        await worker.handle({"shard_id": monitor.shard_id or ""})

    assert triggers(sqs, settings) == {"email": [], "webhook": []}


async def test_the_second_region_seeing_it_up_keeps_the_incident_closed(
    sqs: SQSClient, settings: Settings, membership: ScheduledShardMembership
) -> None:
    """A failure the second region cannot reproduce opens nothing, however often it recurs."""
    add_sinks(settings)
    monitor = enroll(settings, membership, "mon-1")
    second_region = SecondRegion("up")
    worker = build(settings, Site(503), second_region, membership)

    for _ in range(4):
        await worker.handle({"shard_id": monitor.shard_id or ""})

    assert triggers(sqs, settings) == {"email": [], "webhook": []}
    assert len(second_region.requests) == 4


async def test_the_shard_budget_cuts_slow_checks_short(
    settings: Settings, membership: ScheduledShardMembership
) -> None:
    """Checks still running at the budget are cancelled and count as failures."""
    monitor = enroll(settings, membership, "mon-1")
    enroll(settings, membership, "mon-2")
    second_region = SecondRegion("down")
    worker = build(settings, Site(200, delay_s=5.0), second_region, membership, budget_s=0.2)

    started = time.monotonic()
    transitions = await worker.run(monitor.shard_id or "", second_pass=False)
    elapsed = time.monotonic() - started

    assert elapsed < 2.0
    assert len(transitions) == 2
    assert {request.monitor_id for request in second_region.requests} == {"mon-1", "mon-2"}


async def test_a_thirty_second_shard_queues_its_second_pass_once(
    settings: Settings, membership: ScheduledShardMembership
) -> None:
    """The scheduled tick of a 30s shard queues one delayed pass; the pass itself queues none."""
    monitor = enroll(settings, membership, "mon-30", interval_s=30)
    queue = RecordingQueue()
    site = Site(200)
    worker = build(settings, site, SecondRegion("up"), membership, queue=queue)
    shard_id = monitor.shard_id or ""

    await worker.handle({"shard_id": shard_id})
    await worker.handle({"Records": [{"messageId": "m-1", "body": f'{{"shard_id": "{shard_id}"}}'}]})

    assert queue.shards == [shard_id]
    assert len(site.authorizations) == 2


async def test_a_sixty_second_shard_queues_no_second_pass(
    settings: Settings, membership: ScheduledShardMembership
) -> None:
    """Only 30s shards run twice a minute."""
    monitor = enroll(settings, membership, "mon-60")
    queue = RecordingQueue()
    worker = build(settings, Site(200), SecondRegion("up"), membership, queue=queue)

    await worker.handle({"shard_id": monitor.shard_id or ""})

    assert queue.shards == []


async def test_the_sqs_second_pass_is_delayed_thirty_seconds(sqs: SQSClient, settings: Settings) -> None:
    """The second pass sits on the queue for half the interval before it runs."""
    queue = SqsSecondPassQueue(client=sqs, queue_url=settings.check_second_pass_queue_url)

    queue.enqueue("30#0")

    assert sqs.receive_message(QueueUrl=settings.check_second_pass_queue_url).get("Messages", []) == []


async def test_a_paused_member_is_evicted_instead_of_checked(
    settings: Settings, membership: ScheduledShardMembership, scheduler: RecordingScheduler
) -> None:
    """A member whose monitor is paused leaves the shard, and the empty shard loses its schedule."""
    monitor = enroll(settings, membership, "mon-1")
    repository = monitor_repository(settings)
    stored = repository.find(ORG, "mon-1")
    assert stored is not None
    repository.replace(
        monitor.model_copy(update={"paused": True, "version": 2}), stored.sealed_headers, expected_version=1
    )
    site = Site(503)
    worker = build(settings, site, SecondRegion("down"), membership)

    transitions = await worker.run(monitor.shard_id or "", second_pass=False)

    assert transitions == []
    assert site.authorizations == []
    assert shard_repository(settings).members(monitor.shard_id or "") == []
    assert scheduler.live == set()


async def test_a_failing_shard_is_logged_not_raised(settings: Settings, membership: ScheduledShardMembership) -> None:
    """A shard that cannot run waits for its next tick instead of failing the invoke."""
    worker = build(settings, Site(200), SecondRegion("up"), membership)

    response = await worker.handle({"shard_id": "45#0"})

    assert response == {"batchItemFailures": []}


async def test_the_confirmer_entrypoint_reruns_the_check_from_its_region() -> None:
    """The second region's function reruns the one check it is sent, headers included."""
    site = Site(503)
    check = CheckConfig.model_validate({"url": "https://example.com/", "headers": {"Authorization": AUTHORIZATION}})

    answer = await confirm({"check": check.model_dump(mode="json")}, site.prober(SECONDARY))

    confirmation = CheckResult.model_validate(answer)
    assert (confirmation.outcome, confirmation.region) == ("down", SECONDARY)
    assert site.authorizations == [AUTHORIZATION]


async def test_each_shard_run_stores_its_results_and_meters_the_invocation(
    settings: Settings, membership: ScheduledShardMembership
) -> None:
    """Every checked monitor's result is queryable, and the invocation records how many it checked."""
    first = enroll(settings, membership, "mon-1")
    enroll(settings, membership, "mon-2")
    stream = io.StringIO()
    meter = InvocationMeter(environment="staging", function="check-worker", memory_mb=512, enabled=True, stream=stream)
    worker = dataclasses.replace(build(settings, Site(200), SecondRegion("up"), membership), meter=meter)

    await worker.handle({"shard_id": first.shard_id or ""})

    for monitor_id in ("mon-1", "mon-2"):
        page, _ = result_repository(settings).page(ORG, monitor_id, ResultQuery(), limit=10, start_key=None)
        assert [entry.result.outcome for entry in page] == ["up"]
    document = json.loads(stream.getvalue())
    assert (document["Invocations"], document["Checks"]) == (1.0, 2.0)


async def test_the_confirmer_meters_its_one_check() -> None:
    """The second region's function records one check per invocation."""
    stream = io.StringIO()
    meter = InvocationMeter(
        environment="staging", function="check-confirmer", memory_mb=256, enabled=True, stream=stream
    )
    check = CheckConfig.model_validate({"url": "https://example.com/"})

    await confirm({"check": check.model_dump(mode="json")}, Site(200).prober(SECONDARY), meter)

    document = json.loads(stream.getvalue())
    assert (document["Function"], document["Checks"]) == ("check-confirmer", 1.0)


@pytest.mark.parametrize(("status", "value"), [(200, 1.0), (503, 0.0)])
async def test_only_the_canary_writes_the_canary_metric(
    settings: Settings, membership: ScheduledShardMembership, status: int, value: float
) -> None:
    """Customers' checks, even one reusing the canary's monitor id, write no canary metric."""
    customer = enroll(settings, membership, "mon-1")
    enroll(settings, membership, CANARY_MONITOR_ID)
    stream = io.StringIO()
    canary = CanaryMeter(environment="staging", enabled=True, stream=stream)
    worker = dataclasses.replace(build(settings, Site(status), SecondRegion("down"), membership), canary=canary)

    await worker.handle({"shard_id": customer.shard_id or ""})
    assert stream.getvalue() == ""

    monitors = monitor_repository(settings)
    membership.join(
        store_monitor(monitors, ENVELOPE, org_id=SYSTEM_ORG_ID, monitor_id=CANARY_MONITOR_ID, interval_s=300)
    )
    stored = monitors.find(SYSTEM_ORG_ID, CANARY_MONITOR_ID)
    assert stored is not None
    await worker.handle({"shard_id": stored.monitor.shard_id or ""})

    lines = stream.getvalue().splitlines()
    assert [json.loads(line)["CanaryUp"] for line in lines] == [value]
