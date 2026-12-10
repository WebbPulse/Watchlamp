"""Shard membership on the single table, with one schedule per non-empty shard."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import boto3
import pytest

from app.domains.checks.models import MAX_SHARD_SIZE
from app.domains.monitors.shards import (
    EventBridgeShardScheduler,
    NoopShardMembership,
    ScheduledShardMembership,
    ShardRepository,
    make_shard_id,
    schedule_name,
    shard_interval,
    shard_membership,
    shard_pk,
    shard_repository,
)
from app.settings import Settings, get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B
from tests.domains.monitors.fakes import RecordingScheduler, store_monitor

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table
    from mypy_boto3_scheduler import EventBridgeSchedulerClient
    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.monitors.repository import MonitorRepository

WORKER_ARN = "arn:aws:lambda:us-west-2:123456789012:function:watchlamp-test-check-worker:live"
ROLE_ARN = "arn:aws:iam::123456789012:role/watchlamp-test-check-scheduler"


@pytest.fixture
def shard_repo(table: Table) -> ShardRepository:
    """Return the shard repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    return shard_repository(get_settings())


@pytest.fixture
def scheduler() -> RecordingScheduler:
    """Return a scheduler that records which schedules exist.

    Returns:
        The scheduler.
    """
    return RecordingScheduler()


@pytest.fixture
def membership(shard_repo: ShardRepository, scheduler: RecordingScheduler) -> ScheduledShardMembership:
    """Return shard membership over the mocked table and the recording scheduler.

    Args:
        shard_repo: The shard repository.
        scheduler: The recording scheduler.

    Returns:
        The membership.
    """
    return ScheduledShardMembership(repository=shard_repo, scheduler=scheduler)


def test_shard_ids_name_their_interval_and_schedule() -> None:
    """A shard id carries its interval, and its schedule name is safe for EventBridge."""
    shard_id = make_shard_id(30, 4)

    assert shard_id == "30#4"
    assert shard_interval(shard_id) == 30
    assert shard_pk(shard_id) == "SHARD#30#4"
    assert schedule_name(shard_id) == "shard-30-4"


@pytest.mark.parametrize("shard_id", ["45#0", "60", "sixty#0", "60#x"])
def test_a_malformed_shard_id_is_refused(shard_id: str) -> None:
    """A shard id that names no monitor interval or index is refused."""
    with pytest.raises(ValueError, match="shard"):
        shard_interval(shard_id)


def test_no_monitors_means_no_schedules(membership: ScheduledShardMembership, scheduler: RecordingScheduler) -> None:
    """Shards cost nothing at rest: no member, no schedule."""
    _ = membership

    assert scheduler.live == set()
    assert scheduler.ensured == []


def test_the_first_member_schedules_its_shard_once(
    membership: ScheduledShardMembership,
    scheduler: RecordingScheduler,
    shard_repo: ShardRepository,
    repository: MonitorRepository,
    envelope: SecretEnvelope,
) -> None:
    """Joining records the monitor's shard, and only the first member creates the schedule."""
    first = store_monitor(repository, envelope, org_id=ORG_A, monitor_id="mon-1")
    second = store_monitor(repository, envelope, org_id=ORG_B, monitor_id="mon-2")

    membership.join(first)
    membership.join(second)

    meta = shard_repo.meta("60#0")
    assert meta is not None
    assert meta.member_count == 2
    assert meta.schedule_arn is not None
    assert scheduler.ensured == ["60#0"]
    assert {(m.org_id, m.monitor_id) for m in shard_repo.members("60#0")} == {(ORG_A, "mon-1"), (ORG_B, "mon-2")}
    stored = repository.find(ORG_A, "mon-1")
    assert stored is not None
    assert stored.monitor.shard_id == "60#0"


def test_the_last_member_leaving_deletes_the_schedule(
    membership: ScheduledShardMembership,
    scheduler: RecordingScheduler,
    shard_repo: ShardRepository,
    repository: MonitorRepository,
    envelope: SecretEnvelope,
) -> None:
    """A shard keeps its schedule while it has members and loses it when it empties."""
    store_monitor(repository, envelope, org_id=ORG_A, monitor_id="mon-1")
    store_monitor(repository, envelope, org_id=ORG_A, monitor_id="mon-2")
    for monitor_id in ("mon-1", "mon-2"):
        stored = repository.find(ORG_A, monitor_id)
        assert stored is not None
        membership.join(stored.monitor)

    for monitor_id, still_scheduled in (("mon-1", True), ("mon-2", False)):
        stored = repository.find(ORG_A, monitor_id)
        assert stored is not None
        membership.leave(stored.monitor)
        assert ("60#0" in scheduler.live) is still_scheduled

    meta = shard_repo.meta("60#0")
    assert meta is not None
    assert (meta.member_count, meta.schedule_arn) == (0, None)
    assert shard_repo.members("60#0") == []
    left = repository.find(ORG_A, "mon-1")
    assert left is not None
    assert left.monitor.shard_id is None


def test_rejoining_after_empty_schedules_again(
    membership: ScheduledShardMembership,
    scheduler: RecordingScheduler,
    repository: MonitorRepository,
    envelope: SecretEnvelope,
) -> None:
    """A shard emptied and refilled gets its schedule back."""
    store_monitor(repository, envelope, org_id=ORG_A, monitor_id="mon-1")
    for _ in range(2):
        stored = repository.find(ORG_A, "mon-1")
        assert stored is not None
        membership.join(stored.monitor)
        rejoined = repository.find(ORG_A, "mon-1")
        assert rejoined is not None
        membership.leave(rejoined.monitor)
    stored = repository.find(ORG_A, "mon-1")
    assert stored is not None
    membership.join(stored.monitor)

    assert scheduler.ensured == ["60#0", "60#0", "60#0"]
    assert scheduler.deleted == ["60#0", "60#0"]
    assert scheduler.live == {"60#0"}


def test_a_monitor_already_in_a_shard_does_not_join_twice(
    membership: ScheduledShardMembership,
    shard_repo: ShardRepository,
    repository: MonitorRepository,
    envelope: SecretEnvelope,
) -> None:
    """A repeated join leaves the monitor counted once."""
    store_monitor(repository, envelope, org_id=ORG_A, monitor_id="mon-1")
    stored = repository.find(ORG_A, "mon-1")
    assert stored is not None

    membership.join(stored.monitor)
    membership.join(stored.monitor)

    meta = shard_repo.meta("60#0")
    assert meta is not None
    assert meta.member_count == 1


def test_a_full_shard_spills_into_the_next(
    membership: ScheduledShardMembership,
    scheduler: RecordingScheduler,
    repository: MonitorRepository,
    envelope: SecretEnvelope,
    table: Table,
) -> None:
    """A monitor joining an interval whose first shard is full lands in the second."""
    table.put_item(Item={"PK": shard_pk("180#0"), "SK": "META", "member_count": MAX_SHARD_SIZE, "interval_s": 180})
    monitor = store_monitor(repository, envelope, org_id=ORG_A, monitor_id="mon-1", interval_s=180)

    membership.join(monitor)

    stored = repository.find(ORG_A, "mon-1")
    assert stored is not None
    assert stored.monitor.shard_id == "180#1"
    assert scheduler.ensured == ["180#1"]
    assert [m.monitor_id for m in membership.repository.members("180#1")] == ["mon-1"]


def test_leaving_with_no_shard_recorded_changes_nothing(
    membership: ScheduledShardMembership,
    scheduler: RecordingScheduler,
    repository: MonitorRepository,
    envelope: SecretEnvelope,
) -> None:
    """A monitor that never joined leaves without touching any schedule."""
    monitor = store_monitor(repository, envelope, org_id=ORG_A, monitor_id="mon-1")

    membership.leave(monitor)

    assert scheduler.deleted == []


def test_settings_without_a_schedule_group_keep_membership_a_noop() -> None:
    """Membership stays a no-op until the scheduler group, role and worker are all configured."""
    assert isinstance(shard_membership(Settings()), NoopShardMembership)
    assert isinstance(
        shard_membership(Settings(check_schedule_group="g", check_worker_arn=WORKER_ARN)), NoopShardMembership
    )
    configured = Settings(check_schedule_group="g", check_worker_arn=WORKER_ARN, check_scheduler_role_arn=ROLE_ARN)
    assert isinstance(shard_membership(configured), ScheduledShardMembership)


@pytest.fixture
def scheduler_client(table: Table) -> EventBridgeSchedulerClient:
    """Return a mocked EventBridge Scheduler client with the checks group created.

    Args:
        table: The created single table, which starts the mock.

    Returns:
        The client.
    """
    _ = table
    client: EventBridgeSchedulerClient = boto3.client("scheduler")
    client.create_schedule_group(Name="watchlamp-test-checks")
    return client


def test_the_eventbridge_scheduler_creates_one_schedule_per_shard(scheduler_client: EventBridgeSchedulerClient) -> None:
    """The schedule invokes the worker on the shard's rate with the shard id, and ensure is idempotent."""
    scheduler = EventBridgeShardScheduler(
        client=scheduler_client, group="watchlamp-test-checks", target_arn=WORKER_ARN, role_arn=ROLE_ARN
    )

    arn = scheduler.ensure("30#0")
    again = scheduler.ensure("30#0")

    assert arn == again
    schedule = scheduler_client.get_schedule(Name="shard-30-0", GroupName="watchlamp-test-checks")
    assert schedule["ScheduleExpression"] == "rate(1 minute)"
    assert schedule["Target"]["Arn"] == WORKER_ARN
    assert schedule["Target"]["RoleArn"] == ROLE_ARN
    assert json.loads(schedule["Target"].get("Input", "")) == {"shard_id": "30#0"}


def test_the_eventbridge_scheduler_deletes_idempotently(scheduler_client: EventBridgeSchedulerClient) -> None:
    """Deleting a schedule that is already gone is not an error."""
    scheduler = EventBridgeShardScheduler(
        client=scheduler_client, group="watchlamp-test-checks", target_arn=WORKER_ARN, role_arn=ROLE_ARN
    )
    scheduler.ensure("300#2")

    scheduler.delete("300#2")
    scheduler.delete("300#2")

    assert scheduler_client.list_schedules(GroupName="watchlamp-test-checks")["Schedules"] == []
