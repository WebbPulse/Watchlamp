"""The check worker: runs one shard of monitors on its schedule, and the confirmer's entrypoint.

EventBridge Scheduler invokes `handler` with `{"shard_id": ...}` on each shard's interval.
The worker loads the shard's members with one query, opens each monitor's header values,
probes them concurrently within the shard budget and feeds the results through the engine
`incident_engine` builds, so a confirmed outage opens one incident and alerts every enabled
sink. A 30-second shard runs once a minute and queues its second pass on SQS with a
30-second delay; that pass arrives as an SQS record and runs the shard again.

A member whose monitor is gone, paused or recorded in another shard is evicted rather than
checked. A shard that fails is logged and not retried: the next tick checks it again.

`confirm_handler` is the same code deployed in the second region. It re-runs the one check
it is sent and answers with the result.

Each invocation of either writes one cost metric line, its duration and how many monitors
it checked, so the cost of a check can be read off CloudWatch.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Final, Protocol, TypedDict

import boto3
from pydantic import BaseModel, ConfigDict
from webbpulse.identity.crypto import EnvelopeDecryptionFailed, MasterKeyUnavailable
from webbpulse.logging import configure_logging

from app.crypto import master_key_source
from app.domains.checks.confirmer import BotoLambdaInvoker, ConfirmRequest, LambdaConfirmer, arn_region
from app.domains.checks.cost import InvocationMeter, invocation_meter
from app.domains.checks.models import MAX_SHARD_SIZE
from app.domains.checks.probe import SHARD_BUDGET_S, Prober
from app.domains.incidents.engine import (
    Confirmer,
    IncidentEngine,
    MonitoredCheck,
    ProberConfirmer,
    incident_engine,
)
from app.domains.monitors.repository import MonitorRepository, monitor_repository
from app.domains.monitors.secrets import MissingHeaderValueError, monitor_header_envelope, open_headers
from app.domains.monitors.shards import (
    ScheduledShardMembership,
    ShardRepository,
    shard_interval,
    shard_membership,
    shard_repository,
)
from app.settings import Settings, get_settings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mypy_boto3_sqs import SQSClient
    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.checks.models import CheckConfig, CheckResult
    from app.domains.incidents.models import TransitionResult

logger = logging.getLogger(__name__)

SECOND_PASS_DELAY_S: Final = 30
TWICE_A_MINUTE_S: Final = 30
LOCAL_REGION: Final = "local"


class ShardEvent(TypedDict):
    """The payload a shard's schedule invokes the worker with."""

    shard_id: str


class SqsRecord(TypedDict):
    """The fields of one SQS record the worker reads."""

    messageId: str
    body: str


class SqsEvent(TypedDict):
    """An SQS batch of second passes."""

    Records: list[SqsRecord]


class BatchResponse(TypedDict):
    """The partial batch response; a second pass is never retried, so it is always empty."""

    batchItemFailures: list[dict[str, str]]


class ConfirmEvent(TypedDict):
    """What the confirmer function is invoked with: one check, as `ConfirmRequest` reads it."""

    check: dict[str, object]


class SecondPass(BaseModel):
    """The SQS message that runs a 30-second shard's second pass."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    shard_id: str


class SecondPassQueue(Protocol):
    """Delays a shard's second pass."""

    def enqueue(self, shard_id: str) -> None:
        """Queue the shard to run again in 30 seconds.

        Args:
            shard_id: The shard.
        """
        ...


class ShardEvictor(Protocol):
    """Takes a stale member out of its shard."""

    def evict(self, shard_id: str, org_id: str, monitor_id: str) -> None:
        """Take a monitor out of a shard.

        Args:
            shard_id: The shard.
            org_id: The monitor's org.
            monitor_id: The monitor.
        """
        ...


@dataclass(frozen=True, slots=True)
class SqsSecondPassQueue:
    """The SQS queue second passes are delayed on.

    Attributes:
        client: The SQS client.
        queue_url: The queue.
    """

    client: SQSClient
    queue_url: str

    def enqueue(self, shard_id: str) -> None:
        """Queue the shard to run again in 30 seconds.

        Args:
            shard_id: The shard.
        """
        self.client.send_message(
            QueueUrl=self.queue_url,
            MessageBody=SecondPass(shard_id=shard_id).model_dump_json(),
            DelaySeconds=SECOND_PASS_DELAY_S,
        )


@dataclass(frozen=True, slots=True)
class BudgetedProber:
    """A prober whose shard runs stop at the worker's budget.

    Attributes:
        prober: The primary region's prober.
        budget_s: The most seconds one shard's probes may take.
    """

    prober: Prober
    budget_s: float

    async def run_shard(self, configs: Sequence[CheckConfig]) -> list[CheckResult]:
        """Run the checks within the budget.

        Args:
            configs: The shard's checks.

        Returns:
            One result per check, in the order given.
        """
        return await self.prober.run_shard(configs, budget_s=self.budget_s)


@dataclass(frozen=True, slots=True)
class CheckWorker:
    """Runs shards of checks through the incident engine.

    Attributes:
        shards: The shard partitions.
        monitors: The monitors.
        envelope: Opens monitor header values.
        engine: The engine `incident_engine` built.
        prober: The primary region's prober.
        evictor: Takes stale members out of their shard.
        second_pass: Where a 30-second shard's second pass is queued, or None where there is none.
        budget_s: The most seconds one shard's probes may take.
        meter: Records each invocation's duration and checks, or None to record nothing.
    """

    shards: ShardRepository
    monitors: MonitorRepository
    envelope: SecretEnvelope
    engine: IncidentEngine
    prober: Prober
    evictor: ShardEvictor
    second_pass: SecondPassQueue | None
    budget_s: float = SHARD_BUDGET_S
    meter: InvocationMeter | None = None

    def targets(self, shard_id: str) -> list[MonitoredCheck]:
        """Load a shard's active monitors with their header values opened.

        Args:
            shard_id: The shard.

        Returns:
            The checks to run, at most a shard's size.
        """
        targets: list[MonitoredCheck] = []
        for member in self.shards.members(shard_id):
            stored = self.monitors.find(member.org_id, member.monitor_id)
            if stored is None or stored.monitor.paused or stored.monitor.shard_id != shard_id:
                logger.info("evicting stale member %s from shard %s", member.monitor_id, shard_id)
                self.evictor.evict(shard_id, member.org_id, member.monitor_id)
                continue
            try:
                check = open_headers(self.envelope, stored, org_id=member.org_id, monitor_id=member.monitor_id)
            except (MissingHeaderValueError, EnvelopeDecryptionFailed, MasterKeyUnavailable):
                logger.exception("cannot open the headers of monitor %s; skipping it", member.monitor_id)
                continue
            targets.append(
                MonitoredCheck(
                    org_id=member.org_id,
                    monitor_id=member.monitor_id,
                    threshold=stored.monitor.threshold,
                    check=check,
                )
            )
        return targets[:MAX_SHARD_SIZE]

    async def run(self, shard_id: str, *, second_pass: bool) -> list[TransitionResult]:
        """Run one shard, queueing a 30-second shard's second pass first.

        Args:
            shard_id: The shard.
            second_pass: True when this is the delayed second pass.

        Returns:
            Each checked monitor's transition.
        """
        if shard_interval(shard_id) == TWICE_A_MINUTE_S and not second_pass and self.second_pass is not None:
            self.second_pass.enqueue(shard_id)
        targets = self.targets(shard_id)
        if not targets:
            return []
        return await self.engine.run_shard(BudgetedProber(self.prober, self.budget_s), targets)

    async def handle(self, event: ShardEvent | SqsEvent) -> BatchResponse:
        """Run the shard a schedule names, or each second pass in an SQS batch, and meter it.

        Args:
            event: The schedule's payload or the SQS batch.

        Returns:
            An empty partial batch response: a failed shard waits for its next tick.
        """
        if "Records" in event:
            runs = [(SecondPass.model_validate_json(record["body"]).shard_id, True) for record in event["Records"]]
        else:
            runs = [(event["shard_id"], False)]
        started = time.perf_counter()
        checks = 0
        for shard_id, second_pass in runs:
            try:
                checks += len(await self.run(shard_id, second_pass=second_pass))
            except Exception:
                logger.exception("shard %s failed", shard_id)
        if self.meter is not None:
            self.meter.record(checks=checks, duration_s=time.perf_counter() - started)
        return {"batchItemFailures": []}


def _confirmer(settings: Settings, prober: Prober) -> Confirmer:
    """Return the confirmer the settings configure.

    Args:
        settings: The settings naming the confirmer function.
        prober: The primary region's prober, the fallback when the confirmer cannot answer.

    Returns:
        The second-region Lambda confirmer, or an in-process one where none is deployed.
    """
    if not settings.check_confirmer_arn:
        return ProberConfirmer(prober)
    return LambdaConfirmer(
        invoker=BotoLambdaInvoker(region=arn_region(settings.check_confirmer_arn)),
        function_arn=settings.check_confirmer_arn,
        fallback=prober,
    )


def build_worker(settings: Settings) -> CheckWorker:
    """Build the worker for the given settings.

    Args:
        settings: The settings naming the table, queues, scheduler and confirmer.

    Returns:
        The worker, its engine built by `incident_engine`.
    """
    prober = Prober(region=settings.aws_region or LOCAL_REGION)
    membership = shard_membership(settings)
    repository = shard_repository(settings)
    evictor: ShardEvictor = (
        membership
        if isinstance(membership, ScheduledShardMembership)
        else ScheduledShardMembership(repository=repository, scheduler=_NoSchedules())
    )
    second_pass = (
        SqsSecondPassQueue(client=boto3.client("sqs"), queue_url=settings.check_second_pass_queue_url)
        if settings.check_second_pass_queue_url
        else None
    )
    return CheckWorker(
        shards=repository,
        monitors=monitor_repository(settings),
        envelope=monitor_header_envelope(master_key_source(settings)),
        engine=incident_engine(settings, _confirmer(settings, prober)),
        prober=prober,
        evictor=evictor,
        second_pass=second_pass,
        meter=invocation_meter(settings, "check-worker"),
    )


class _NoSchedules:
    """A scheduler for where none is configured: shards run only when invoked by hand."""

    def ensure(self, shard_id: str) -> str:
        """Create nothing.

        Args:
            shard_id: The shard.

        Returns:
            An empty ARN.
        """
        del shard_id
        return ""

    def delete(self, shard_id: str) -> None:
        """Delete nothing.

        Args:
            shard_id: The shard.
        """
        del shard_id


@lru_cache(maxsize=1)
def default_worker() -> CheckWorker:
    """Build the worker for the process settings, once per process.

    Returns:
        The worker.
    """
    settings = get_settings()
    configure_logging(service=f"watchlamp-{settings.environment}-check-worker", environment=settings.environment)
    return build_worker(settings)


def handler(event: ShardEvent | SqsEvent, context: object) -> BatchResponse:
    """Lambda entrypoint for a shard's schedule and its second-pass queue.

    Args:
        event: The schedule's payload or the SQS batch.
        context: The Lambda context, unused.

    Returns:
        The partial batch response.
    """
    del context
    return asyncio.run(default_worker().handle(event))


async def confirm(event: ConfirmEvent, prober: Prober, meter: InvocationMeter | None = None) -> dict[str, object]:
    """Re-run one check from this region.

    Args:
        event: The check to re-run.
        prober: This region's prober.
        meter: Records the invocation's duration and its one check, or None to record nothing.

    Returns:
        The check result as JSON.
    """
    started = time.perf_counter()
    request = ConfirmRequest.model_validate(event)
    result = await prober.check(request.check)
    if meter is not None:
        meter.record(checks=1, duration_s=time.perf_counter() - started)
    return result.model_dump(mode="json")


def confirm_handler(event: ConfirmEvent, context: object) -> dict[str, object]:
    """Lambda entrypoint for the second-region confirmer.

    Args:
        event: The check to re-run.
        context: The Lambda context, unused.

    Returns:
        The check result as JSON.
    """
    del context
    settings = get_settings()
    prober = Prober(region=settings.aws_region or LOCAL_REGION)
    return asyncio.run(confirm(event, prober, invocation_meter(settings, "check-confirmer")))
