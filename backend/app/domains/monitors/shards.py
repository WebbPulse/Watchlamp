"""Shard membership: which interval shard each active monitor is checked in.

Active monitors are grouped by interval into shards of up to `MAX_SHARD_SIZE`. A shard is
one partition on the single table, `SHARD#<interval>#<n>`: a `META` item counting its
members and naming its schedule, and one `MON#<monitor>` item per member. Joining and
leaving are each one transaction over the count, the member item and the monitor's
`shard_id`, so a shard never holds more than its size and a monitor sits in one shard.

Each shard that has members owns one EventBridge Scheduler schedule invoking the check
worker with `{"shard_id": ...}`. The schedule is created with the first member and deleted
with the last, so with no monitors there are no schedules. Creating and deleting are
idempotent and re-checked against the stored count after each change, so a join racing the
last leave still leaves a shard with members scheduled.

`repair_member` and `repair_schedule` compare what is stored with what exists and put a
difference right. The canary runs them on every deploy.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol, cast, get_args

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from botocore.validate import validate_parameters
from webbpulse.dynamodb import ConditionFailed, Repository, TransactionCanceled

from app.db import TABLE
from app.domains.checks.models import MAX_SHARD_SIZE
from app.domains.monitors.models import IntervalSeconds
from app.domains.monitors.repository import monitor_key

if TYPE_CHECKING:
    from boto3.dynamodb.conditions import ConditionBase
    from mypy_boto3_scheduler import EventBridgeSchedulerClient
    from mypy_boto3_scheduler.type_defs import CreateScheduleInputTypeDef, GetScheduleOutputTypeDef

    from app.domains.monitors.models import Monitor
    from app.settings import Settings

logger = logging.getLogger(__name__)

SHARD_PREFIX: Final = "SHARD#"
META_SK: Final = "META"
MEMBER_PREFIX: Final = "MON#"
COUNT_ATTRIBUTE: Final = "member_count"
SCHEDULE_ATTRIBUTE: Final = "schedule_arn"
MAX_SHARDS_PER_INTERVAL: Final = 10_000
SCHEDULE_RATES: Final[dict[IntervalSeconds, str]] = {
    30: "rate(1 minute)",
    60: "rate(1 minute)",
    180: "rate(3 minutes)",
    300: "rate(5 minutes)",
}
"""Each interval's schedule. A 30-second shard runs every minute and queues a second pass."""


class ShardMembership(Protocol):
    """Places active monitors into check shards and takes them out again."""

    def join(self, monitor: Monitor) -> None:
        """Add an active monitor to a shard for its interval.

        Args:
            monitor: The monitor that became active.
        """
        ...

    def leave(self, monitor: Monitor) -> None:
        """Remove a monitor from its shard, deleting the shard's schedule when it empties.

        Args:
            monitor: The monitor that was paused or deleted.
        """
        ...


class NoopShardMembership:
    """A shard membership that does nothing, where no scheduler is configured."""

    def join(self, monitor: Monitor) -> None:
        """Ignore a monitor becoming active.

        Args:
            monitor: The monitor, unused.
        """
        _ = monitor

    def leave(self, monitor: Monitor) -> None:
        """Ignore a monitor leaving.

        Args:
            monitor: The monitor, unused.
        """
        _ = monitor


class ShardFullError(Exception):
    """The shard already holds `MAX_SHARD_SIZE` members."""


def make_shard_id(interval_s: IntervalSeconds, index: int) -> str:
    """Name one interval's nth shard.

    Args:
        interval_s: The shard's check interval.
        index: The shard's position among that interval's shards.

    Returns:
        The shard id, `<interval>#<n>`.
    """
    return f"{interval_s}#{index}"


def shard_interval(shard_id: str) -> IntervalSeconds:
    """Read the check interval a shard id names.

    Args:
        shard_id: The shard id.

    Returns:
        The interval in seconds.

    Raises:
        ValueError: When the id is malformed or names an interval monitors cannot have.
    """
    interval, _, index = shard_id.partition("#")
    if not interval.isdigit() or not index.isdigit():
        msg = f"malformed shard id {shard_id!r}"
        raise ValueError(msg)
    value = int(interval)
    for allowed in get_args(IntervalSeconds):
        if allowed == value:
            return cast("IntervalSeconds", allowed)
    msg = f"shard {shard_id!r} names no monitor interval"
    raise ValueError(msg)


def shard_pk(shard_id: str) -> str:
    """Return a shard's partition key.

    Args:
        shard_id: The shard id.

    Returns:
        `SHARD#<shard_id>`.
    """
    return f"{SHARD_PREFIX}{shard_id}"


def schedule_name(shard_id: str) -> str:
    """Return the name of a shard's schedule, which allows no `#`.

    Args:
        shard_id: The shard id.

    Returns:
        `shard-<interval>-<n>`.
    """
    return "shard-" + shard_id.replace("#", "-")


@dataclass(frozen=True, slots=True)
class ShardMember:
    """One monitor a shard checks.

    Attributes:
        org_id: The monitor's org.
        monitor_id: The monitor.
    """

    org_id: str
    monitor_id: str


@dataclass(frozen=True, slots=True)
class ShardMeta:
    """A shard's count and schedule.

    Attributes:
        shard_id: The shard.
        member_count: How many monitors it holds.
        schedule_arn: Its schedule, or None while it has none.
    """

    shard_id: str
    member_count: int
    schedule_arn: str | None


class ShardRepository(Repository):
    """Shard partitions on the single table."""

    logical_name = TABLE

    def meta(self, shard_id: str) -> ShardMeta | None:
        """Read a shard's count and schedule, consistently.

        Args:
            shard_id: The shard.

        Returns:
            The shard's meta, or None when it has never held a member.
        """
        item = self.get({"PK": shard_pk(shard_id), "SK": META_SK}, consistent=True)
        if item is None:
            return None
        arn = item.get(SCHEDULE_ATTRIBUTE)
        return ShardMeta(
            shard_id=shard_id,
            member_count=int(item.get(COUNT_ATTRIBUTE, 0)),
            schedule_arn=arn if isinstance(arn, str) else None,
        )

    def members(self, shard_id: str) -> list[ShardMember]:
        """Read every member of a shard with one query.

        Args:
            shard_id: The shard.

        Returns:
            Its members.
        """
        condition: ConditionBase = Key("PK").eq(shard_pk(shard_id)) & Key("SK").begins_with(MEMBER_PREFIX)
        return [
            ShardMember(org_id=str(item["org_id"]), monitor_id=str(item["SK"]).removeprefix(MEMBER_PREFIX))
            for item in self.iter_all(self.query_pages(condition, consistent=True), reason="completeness-check")
        ]

    def holds(self, shard_id: str, monitor_id: str) -> bool:
        """Report whether a shard lists a monitor as a member.

        Args:
            shard_id: The shard.
            monitor_id: The monitor.

        Returns:
            True when it does.
        """
        key = {"PK": shard_pk(shard_id), "SK": f"{MEMBER_PREFIX}{monitor_id}"}
        return self.get(key, consistent=True) is not None

    def add(self, shard_id: str, monitor: Monitor) -> bool:
        """Join a monitor to a shard in one transaction, if the shard has room.

        Args:
            shard_id: The shard.
            monitor: The monitor.

        Returns:
            True when it joined; False when it is already in a shard or no longer exists.

        Raises:
            ShardFullError: When the shard is full.
        """
        pk = shard_pk(shard_id)
        actions = [
            self.update_action(
                {"PK": pk, "SK": META_SK},
                update_expression="ADD #count :one SET interval_s = :interval",
                expression_names={"#count": COUNT_ATTRIBUTE},
                expression_values={":one": 1, ":interval": monitor.interval_s, ":max": MAX_SHARD_SIZE},
                condition="attribute_not_exists(#count) OR #count < :max",
            ),
            self.put_action(
                {"PK": pk, "SK": f"{MEMBER_PREFIX}{monitor.monitor_id}", "org_id": monitor.org_id},
                condition="attribute_not_exists(PK)",
            ),
            self.update_action(
                monitor_key(monitor.org_id, monitor.monitor_id),
                update_expression="SET shard_id = :shard",
                expression_values={":shard": shard_id},
                condition="attribute_exists(PK) AND attribute_not_exists(shard_id)",
            ),
        ]
        try:
            self.transact_write(actions)
        except TransactionCanceled as error:
            codes = [reason.get("Code") for reason in error.reasons]
            if codes and codes[0] == "ConditionalCheckFailed":
                raise ShardFullError(shard_id) from error
            if error.conditional_check_failed:
                return False
            raise
        return True

    def remove(self, shard_id: str, monitor_id: str) -> bool:
        """Take a monitor out of a shard and uncount it in one transaction.

        Args:
            shard_id: The shard.
            monitor_id: The monitor.

        Returns:
            True when it was a member; False when it was not.
        """
        pk = shard_pk(shard_id)
        actions = [
            self.delete_action({"PK": pk, "SK": f"{MEMBER_PREFIX}{monitor_id}"}, condition="attribute_exists(PK)"),
            self.update_action(
                {"PK": pk, "SK": META_SK},
                update_expression="ADD #count :minus",
                expression_names={"#count": COUNT_ATTRIBUTE},
                expression_values={":minus": -1},
            ),
        ]
        try:
            self.transact_write(actions)
        except TransactionCanceled as error:
            if error.conditional_check_failed:
                return False
            raise
        return True

    def clear_monitor_shard(self, org_id: str, monitor_id: str, shard_id: str) -> None:
        """Forget a monitor's shard on its item, if it still exists and names that shard.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            shard_id: The shard it left.
        """
        try:
            self.update(
                monitor_key(org_id, monitor_id),
                update_expression="REMOVE shard_id",
                expression_values={":shard": shard_id},
                condition="attribute_exists(PK) AND shard_id = :shard",
            )
        except ConditionFailed:
            return

    def record_schedule(self, shard_id: str, schedule_arn: str) -> bool:
        """Store a shard's schedule while it still has members.

        Args:
            shard_id: The shard.
            schedule_arn: The schedule.

        Returns:
            False when the shard emptied meanwhile.
        """
        try:
            self.update(
                {"PK": shard_pk(shard_id), "SK": META_SK},
                update_expression="SET #schedule = :arn",
                expression_names={"#schedule": SCHEDULE_ATTRIBUTE, "#count": COUNT_ATTRIBUTE},
                expression_values={":arn": schedule_arn, ":zero": 0},
                condition="#count > :zero",
            )
        except ConditionFailed:
            return False
        return True

    def forget_schedule(self, shard_id: str) -> bool:
        """Drop a shard's schedule while it is still empty.

        Args:
            shard_id: The shard.

        Returns:
            False when a monitor joined meanwhile.
        """
        try:
            self.update(
                {"PK": shard_pk(shard_id), "SK": META_SK},
                update_expression="REMOVE #schedule",
                expression_names={"#schedule": SCHEDULE_ATTRIBUTE, "#count": COUNT_ATTRIBUTE},
                expression_values={":zero": 0},
                condition="#count = :zero",
            )
        except ConditionFailed:
            return False
        return True


@dataclass(frozen=True, slots=True)
class ScheduleRepair:
    """What checking a shard's schedule found.

    Attributes:
        schedule_arn: The schedule now in place.
        changed: True when it was missing or wrong and was created again.
    """

    schedule_arn: str
    changed: bool


class ShardScheduler(Protocol):
    """Creates and deletes shard schedules."""

    def ensure(self, shard_id: str) -> str:
        """Create a shard's schedule unless it exists.

        Args:
            shard_id: The shard.

        Returns:
            The schedule's ARN.
        """
        ...

    def repair(self, shard_id: str) -> ScheduleRepair:
        """Replace a shard's schedule if it is missing or not what `ensure` creates.

        Args:
            shard_id: The shard.

        Returns:
            The schedule in place and whether it changed.
        """
        ...

    def delete(self, shard_id: str) -> None:
        """Delete a shard's schedule if it exists.

        Args:
            shard_id: The shard.
        """
        ...


def _same_schedule(current: GetScheduleOutputTypeDef, wanted: CreateScheduleInputTypeDef) -> bool:
    """Report whether a schedule runs exactly as it would if created now.

    Args:
        current: The schedule as it exists.
        wanted: The request that would create it.

    Returns:
        True when its rate, state, window and target all match and it never expires.
    """
    return (
        current["ScheduleExpression"] == wanted["ScheduleExpression"]
        and current["State"] == wanted.get("State")
        and current["FlexibleTimeWindow"]["Mode"] == wanted["FlexibleTimeWindow"]["Mode"]
        and current.get("StartDate") is None
        and current.get("EndDate") is None
        and all(current["Target"].get(name) == value for name, value in wanted["Target"].items())
    )


@dataclass(frozen=True, slots=True)
class EventBridgeShardScheduler:
    """Shard schedules in one EventBridge Scheduler group, each invoking the check worker.

    Attributes:
        client: The Scheduler client.
        group: The schedule group.
        target_arn: The check worker alias each schedule invokes.
        role_arn: The role Scheduler assumes to invoke it.
    """

    client: EventBridgeSchedulerClient
    group: str
    target_arn: str
    role_arn: str

    def ensure(self, shard_id: str) -> str:
        """Create a shard's schedule unless it exists.

        A missed run is not retried: the next tick checks the shard again.

        Args:
            shard_id: The shard.

        Returns:
            The schedule's ARN.

        Raises:
            ClientError: When Scheduler refuses for any reason but the schedule existing.
        """
        request = self._request(shard_id)
        try:
            response = self.client.create_schedule(**request)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") != "ConflictException":
                raise
            return self.client.get_schedule(Name=request["Name"], GroupName=self.group)["Arn"]
        return response["ScheduleArn"]

    def repair(self, shard_id: str) -> ScheduleRepair:
        """Replace a shard's schedule if it is missing or not what `ensure` creates.

        The worker's role may not update a schedule, so a wrong one is deleted and created
        again. The replacement is built and validated before the delete. A create that still
        fails raises and leaves the shard unscheduled until the next repair creates it.

        Args:
            shard_id: The shard.

        Returns:
            The schedule in place and whether it changed.

        Raises:
            ParamValidationError: When the replacement is malformed; nothing was deleted.
            ClientError: When Scheduler refuses the read, the delete or the create.
        """
        request = self._request(shard_id)
        shape = self.client.meta.service_model.operation_model("CreateSchedule").input_shape
        if shape is not None:
            validate_parameters(request, shape)
        current = self._current(shard_id)
        if current is not None:
            if _same_schedule(current, request):
                return ScheduleRepair(schedule_arn=current["Arn"], changed=False)
            self.delete(shard_id)
        return ScheduleRepair(schedule_arn=self.client.create_schedule(**request)["ScheduleArn"], changed=True)

    def _request(self, shard_id: str) -> CreateScheduleInputTypeDef:
        """Build the request that creates a shard's schedule.

        Args:
            shard_id: The shard.

        Returns:
            The request.
        """
        return {
            "Name": schedule_name(shard_id),
            "GroupName": self.group,
            "ScheduleExpression": SCHEDULE_RATES[shard_interval(shard_id)],
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "State": "ENABLED",
            "Target": {
                "Arn": self.target_arn,
                "RoleArn": self.role_arn,
                "Input": json.dumps({"shard_id": shard_id}),
                "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60},
            },
        }

    def _current(self, shard_id: str) -> GetScheduleOutputTypeDef | None:
        """Read a shard's schedule.

        Args:
            shard_id: The shard.

        Returns:
            The schedule, or None when it does not exist.

        Raises:
            ClientError: When Scheduler refuses for any reason but the schedule being gone.
        """
        try:
            return self.client.get_schedule(Name=schedule_name(shard_id), GroupName=self.group)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
            return None

    def delete(self, shard_id: str) -> None:
        """Delete a shard's schedule if it exists.

        Args:
            shard_id: The shard.

        Raises:
            ClientError: When Scheduler refuses for any reason but the schedule being gone.
        """
        try:
            self.client.delete_schedule(Name=schedule_name(shard_id), GroupName=self.group)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise


@dataclass(frozen=True, slots=True)
class ScheduledShardMembership:
    """Shard membership on the single table, with one schedule per non-empty shard.

    Attributes:
        repository: The shard partitions.
        scheduler: The shard schedules.
    """

    repository: ShardRepository
    scheduler: ShardScheduler

    def join(self, monitor: Monitor) -> None:
        """Add an active monitor to the first shard for its interval with room.

        Args:
            monitor: The monitor that became active.

        Raises:
            RuntimeError: When every shard for the interval is full.
        """
        for index in range(MAX_SHARDS_PER_INTERVAL):
            shard_id = make_shard_id(monitor.interval_s, index)
            meta = self.repository.meta(shard_id)
            if meta is not None and meta.member_count >= MAX_SHARD_SIZE:
                continue
            try:
                joined = self.repository.add(shard_id, monitor)
            except ShardFullError:
                continue
            if joined:
                self._schedule(shard_id)
            return
        msg = f"every {monitor.interval_s}s shard is full"
        raise RuntimeError(msg)

    def leave(self, monitor: Monitor) -> None:
        """Remove a monitor from its shard, deleting the shard's schedule when it empties.

        Args:
            monitor: The monitor that was paused or deleted, as read before the change.
        """
        if monitor.shard_id is None:
            logger.warning("monitor %s left with no shard recorded", monitor.monitor_id)
            return
        self.evict(monitor.shard_id, monitor.org_id, monitor.monitor_id)

    def evict(self, shard_id: str, org_id: str, monitor_id: str) -> None:
        """Take a monitor out of a named shard, as `leave` does.

        Args:
            shard_id: The shard.
            org_id: The monitor's org.
            monitor_id: The monitor.
        """
        removed = self.repository.remove(shard_id, monitor_id)
        self.repository.clear_monitor_shard(org_id, monitor_id, shard_id)
        if removed:
            self._unschedule_if_empty(shard_id)

    def repair_member(self, monitor: Monitor) -> bool:
        """Put an active monitor in exactly one shard of its interval, if it is not already.

        Args:
            monitor: The active monitor as stored now.

        Returns:
            True when its membership had to change.
        """
        listed = self._shards_listing(monitor)
        if monitor.shard_id is not None and listed == [monitor.shard_id]:
            return False
        for shard_id in {*listed, monitor.shard_id} - {None}:
            self.evict(shard_id, monitor.org_id, monitor.monitor_id)
        self.join(monitor)
        return True

    def repair_schedule(self, shard_id: str) -> bool:
        """Make sure a non-empty shard's schedule really exists and is right.

        Args:
            shard_id: The shard.

        Returns:
            True when the schedule had to be created again.

        Raises:
            RuntimeError: When the shard emptied meanwhile.
        """
        repair = self.scheduler.repair(shard_id)
        if not self.repository.record_schedule(shard_id, repair.schedule_arn):
            self._unschedule_if_empty(shard_id)
            msg = f"shard {shard_id} emptied while its schedule was repaired"
            raise RuntimeError(msg)
        return repair.changed

    def _shards_listing(self, monitor: Monitor) -> list[str]:
        """Find every shard of a monitor's interval that lists it.

        Args:
            monitor: The monitor.

        Returns:
            The shards, in order.
        """
        listed: list[str] = []
        for index in range(MAX_SHARDS_PER_INTERVAL):
            shard_id = make_shard_id(monitor.interval_s, index)
            if self.repository.meta(shard_id) is None:
                break
            if self.repository.holds(shard_id, monitor.monitor_id):
                listed.append(shard_id)
        return listed

    def _schedule(self, shard_id: str) -> None:
        """Make sure a shard that has members has its schedule.

        Args:
            shard_id: The shard.
        """
        meta = self.repository.meta(shard_id)
        if meta is None or meta.member_count == 0 or meta.schedule_arn is not None:
            return
        arn = self.scheduler.ensure(shard_id)
        if not self.repository.record_schedule(shard_id, arn):
            self._unschedule_if_empty(shard_id)

    def _unschedule_if_empty(self, shard_id: str) -> None:
        """Delete an empty shard's schedule, restoring it if a monitor joined meanwhile.

        Args:
            shard_id: The shard.
        """
        meta = self.repository.meta(shard_id)
        if meta is None or meta.member_count > 0:
            return
        self.scheduler.delete(shard_id)
        if not self.repository.forget_schedule(shard_id):
            arn = self.scheduler.ensure(shard_id)
            self.repository.record_schedule(shard_id, arn)


def shard_repository(settings: Settings) -> ShardRepository:
    """Return the shard repository over the single table.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        The repository.
    """
    return ShardRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def shard_membership(settings: Settings) -> ShardMembership:
    """Return the shard membership the settings configure.

    Args:
        settings: The settings naming the schedule group, the worker and the role.

    Returns:
        The scheduled membership, or the no-op one where any of the three is unset.
    """
    if not (settings.check_schedule_group and settings.check_worker_arn and settings.check_scheduler_role_arn):
        return NoopShardMembership()
    return ScheduledShardMembership(
        repository=shard_repository(settings),
        scheduler=EventBridgeShardScheduler(
            client=boto3.client("scheduler", region_name=settings.aws_region),
            group=settings.check_schedule_group,
            target_arn=settings.check_worker_arn,
            role_arn=settings.check_scheduler_role_arn,
        ),
    )
