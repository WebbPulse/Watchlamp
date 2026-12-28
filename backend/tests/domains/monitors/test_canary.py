"""The canary: created through the shared service, idempotent, and repaired when it drifts."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import boto3
import pytest
from botocore.exceptions import ClientError, ParamValidationError
from botocore.stub import Stubber

from app.domains.checks.models import CheckResult, Outcome, Timings
from app.domains.monitors.canary import (
    CANARY_MONITOR_ID,
    CanaryError,
    CanaryMeter,
    CanaryProvisioner,
    canary_definition,
    canary_provisioner,
)
from app.domains.monitors.shards import EventBridgeShardScheduler, ScheduledShardMembership, shard_pk, shard_repository
from app.domains.statuspages.repository import status_page_repository
from app.settings import Settings, get_settings
from app.system_org import SYSTEM_ORG_ID
from tests.domains.monitors.conftest import ORG_A, auth_headers
from tests.domains.monitors.fakes import store_monitor

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table
    from mypy_boto3_scheduler import EventBridgeSchedulerClient
    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.monitors.models import Monitor
    from app.domains.monitors.repository import MonitorRepository

API_URL = "https://api.example.com"
GROUP = "watchlamp-test-checks"
SHARD = "300#0"
SCHEDULE = "shard-300-0"
WORKER_ARN = "arn:aws:lambda:us-west-2:123456789012:function:check-worker:live"
ROLE_ARN = "arn:aws:iam::123456789012:role/check-scheduler"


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
    client.create_schedule_group(Name=GROUP)
    return client


@pytest.fixture
def membership(scheduler_client: EventBridgeSchedulerClient) -> ScheduledShardMembership:
    """Return shard membership over the mocked table and mocked EventBridge Scheduler.

    Args:
        scheduler_client: The mocked client.

    Returns:
        The membership.
    """
    scheduler = EventBridgeShardScheduler(
        client=scheduler_client, group=GROUP, target_arn=WORKER_ARN, role_arn=ROLE_ARN
    )
    return ScheduledShardMembership(repository=shard_repository(get_settings()), scheduler=scheduler)


@pytest.fixture
def provisioner(
    repository: MonitorRepository, envelope: SecretEnvelope, membership: ScheduledShardMembership
) -> CanaryProvisioner:
    """Return the provisioner under test.

    Args:
        repository: The monitor repository.
        envelope: The monitor header envelope.
        membership: The shard membership.

    Returns:
        The provisioner.
    """
    return CanaryProvisioner(
        monitors=repository, envelope=envelope, shards=membership, definition=canary_definition(API_URL)
    )


def canary(repository: MonitorRepository) -> Monitor:
    """Read the stored canary.

    Args:
        repository: The monitor repository.

    Returns:
        The canary.
    """
    stored = repository.find(SYSTEM_ORG_ID, CANARY_MONITOR_ID)
    assert stored is not None
    return stored.monitor


def assert_checked_once(repository: MonitorRepository, membership: ScheduledShardMembership) -> None:
    """Assert the canary sits in one shard, counted once, with a right schedule recorded.

    Args:
        repository: The monitor repository.
        membership: The shard membership.
    """
    shard_id = canary(repository).shard_id
    assert shard_id == SHARD
    assert [member.monitor_id for member in membership.repository.members(SHARD)] == [CANARY_MONITOR_ID]
    meta = membership.repository.meta(SHARD)
    assert meta is not None
    assert meta.member_count == 1
    repair = membership.scheduler.repair(SHARD)
    assert not repair.changed
    assert meta.schedule_arn == repair.schedule_arn


def test_the_first_run_creates_a_scheduled_canary(
    provisioner: CanaryProvisioner, repository: MonitorRepository, membership: ScheduledShardMembership
) -> None:
    """The canary is the system org's 300-second GET of the API's health route."""
    assert provisioner.ensure() == "created"

    stored = canary(repository)
    assert (str(stored.check.url), stored.check.method, stored.interval_s) == (f"{API_URL}/health", "GET", 300)
    assert_checked_once(repository, membership)


def test_running_again_changes_nothing(
    provisioner: CanaryProvisioner, repository: MonitorRepository, membership: ScheduledShardMembership
) -> None:
    """A second deploy finds the canary right and leaves one monitor and one schedule."""
    provisioner.ensure()
    before = canary(repository)

    assert provisioner.ensure() == "unchanged"

    assert canary(repository) == before
    assert repository.monitor_count(SYSTEM_ORG_ID) == 1
    assert_checked_once(repository, membership)


def test_a_missing_schedule_is_created_again(
    provisioner: CanaryProvisioner,
    repository: MonitorRepository,
    membership: ScheduledShardMembership,
    scheduler_client: EventBridgeSchedulerClient,
) -> None:
    """A schedule deleted behind the table's back is restored although the shard still names it."""
    provisioner.ensure()
    scheduler_client.delete_schedule(Name=SCHEDULE, GroupName=GROUP)

    assert provisioner.ensure() == "repaired"

    assert_checked_once(repository, membership)


@pytest.mark.parametrize(
    "drift",
    [
        {"ScheduleExpression": "rate(1 day)"},
        {"State": "DISABLED"},
        {"Target": {"Arn": f"{WORKER_ARN}-old", "RoleArn": ROLE_ARN, "Input": json.dumps({"shard_id": SHARD})}},
        {"Target": {"Arn": WORKER_ARN, "RoleArn": ROLE_ARN, "Input": json.dumps({"shard_id": "300#9"})}},
    ],
    ids=["rate", "state", "target", "input"],
)
def test_a_wrong_schedule_is_replaced(
    provisioner: CanaryProvisioner,
    repository: MonitorRepository,
    membership: ScheduledShardMembership,
    scheduler_client: EventBridgeSchedulerClient,
    drift: dict[str, Any],
) -> None:
    """A schedule that would not run the shard as created now is deleted and created again."""
    provisioner.ensure()
    right = scheduler_client.get_schedule(Name=SCHEDULE, GroupName=GROUP)
    wrong = {
        "ScheduleExpression": right["ScheduleExpression"],
        "FlexibleTimeWindow": {"Mode": "OFF"},
        "State": "ENABLED",
        "Target": right["Target"],
        **drift,
    }
    scheduler_client.update_schedule(Name=SCHEDULE, GroupName=GROUP, **wrong)

    assert provisioner.ensure() == "repaired"

    assert_checked_once(repository, membership)


def test_a_lost_member_item_is_rejoined(
    provisioner: CanaryProvisioner,
    repository: MonitorRepository,
    membership: ScheduledShardMembership,
) -> None:
    """A canary that names a shard which no longer lists it would never be checked."""
    provisioner.ensure()
    membership.repository.remove(SHARD, CANARY_MONITOR_ID)

    assert provisioner.ensure() == "repaired"

    assert_checked_once(repository, membership)


def test_a_lost_shard_id_is_rejoined(
    provisioner: CanaryProvisioner, repository: MonitorRepository, membership: ScheduledShardMembership
) -> None:
    """A shard listing a canary that names no shard would evict it on its next run."""
    provisioner.ensure()
    membership.repository.clear_monitor_shard(SYSTEM_ORG_ID, CANARY_MONITOR_ID, SHARD)

    assert provisioner.ensure() == "repaired"

    assert_checked_once(repository, membership)


def test_repair_leaves_a_customer_in_the_same_shard_alone(
    provisioner: CanaryProvisioner,
    repository: MonitorRepository,
    membership: ScheduledShardMembership,
    envelope: SecretEnvelope,
) -> None:
    """Rejoining the canary keeps the shard's other member and its count."""
    provisioner.ensure()
    membership.join(store_monitor(repository, envelope, org_id=ORG_A, monitor_id="mon-1", interval_s=300))
    membership.repository.clear_monitor_shard(SYSTEM_ORG_ID, CANARY_MONITOR_ID, SHARD)

    provisioner.ensure()

    members = {member.monitor_id for member in membership.repository.members(SHARD)}
    meta = membership.repository.meta(SHARD)
    assert members == {CANARY_MONITOR_ID, "mon-1"}
    assert meta is not None
    assert meta.member_count == 2


def test_a_changed_definition_is_restored(
    provisioner: CanaryProvisioner, repository: MonitorRepository, membership: ScheduledShardMembership
) -> None:
    """A paused canary pointing elsewhere goes back to its definition and is checked again."""
    provisioner.ensure()
    drifted = canary(repository).model_copy(
        update={"paused": True, "state": "paused", "check": canary_definition("https://old.example.com").check}
    )
    repository.replace(drifted, {}, expected_version=drifted.version)

    assert provisioner.ensure() == "repaired"

    stored = canary(repository)
    assert (str(stored.check.url), stored.paused, stored.state) == (f"{API_URL}/health", False, "pending")
    assert_checked_once(repository, membership)


def test_a_failed_create_raises_and_the_next_run_repairs(
    provisioner: CanaryProvisioner,
    repository: MonitorRepository,
    membership: ScheduledShardMembership,
    scheduler_client: EventBridgeSchedulerClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the replacement cannot be created the deploy sees the error, and a rerun is the repair."""
    provisioner.ensure()
    right = scheduler_client.get_schedule(Name=SCHEDULE, GroupName=GROUP)
    scheduler_client.update_schedule(
        Name=SCHEDULE,
        GroupName=GROUP,
        ScheduleExpression="rate(1 day)",
        FlexibleTimeWindow={"Mode": "OFF"},
        Target=right["Target"],
    )

    def refuse(**_request: object) -> None:
        """Refuse the create as Scheduler does when it is throttled.

        Args:
            _request: The create request, unused.

        Raises:
            ClientError: Always.
        """
        raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "CreateSchedule")

    with monkeypatch.context() as patched:
        patched.setattr(scheduler_client, "create_schedule", refuse)
        with pytest.raises(ClientError, match="ThrottlingException"):
            provisioner.ensure()

    assert provisioner.ensure() == "repaired"
    assert_checked_once(repository, membership)


def test_a_malformed_replacement_deletes_nothing(scheduler_client: EventBridgeSchedulerClient) -> None:
    """The replacement is validated before the wrong schedule is even read."""
    scheduler = EventBridgeShardScheduler(client=scheduler_client, group=GROUP, target_arn="", role_arn=ROLE_ARN)

    with Stubber(scheduler_client) as stub, pytest.raises(ParamValidationError):
        scheduler.repair(SHARD)

    stub.assert_no_pending_responses()


def test_a_canary_that_cannot_join_raises(
    provisioner: CanaryProvisioner, membership: ScheduledShardMembership, table: Table
) -> None:
    """A member item left in a shard with no count blocks the join, which must fail loudly."""
    provisioner.ensure()
    table.delete_item(Key={"PK": shard_pk(SHARD), "SK": "META"})
    membership.repository.clear_monitor_shard(SYSTEM_ORG_ID, CANARY_MONITOR_ID, SHARD)

    with pytest.raises(CanaryError, match="did not join"):
        provisioner.ensure()


@pytest.mark.parametrize(
    "settings",
    [
        Settings(check_schedule_group="g", check_worker_arn=WORKER_ARN, check_scheduler_role_arn=ROLE_ARN),
        Settings(api_url="http://api.example.com"),
        Settings(api_url=API_URL),
    ],
    ids=["no-api-url", "plain-http", "no-scheduler"],
)
def test_missing_configuration_raises(settings: Settings) -> None:
    """A deploy without the API origin or the scheduler fails instead of skipping the canary."""
    with pytest.raises(CanaryError):
        canary_provisioner(settings)


@pytest.mark.parametrize(("outcome", "value"), [("up", 1.0), ("down", 0.0), ("degraded", 0.0)])
def test_the_metric_carries_only_fixed_dimensions(outcome: Outcome, value: float) -> None:
    """The canary metric is 1 only when up and names no org or monitor."""
    stream = io.StringIO()
    result = CheckResult(
        outcome=outcome,
        status_code=200,
        latency_ms=12.0,
        timings=Timings(),
        error_kind=None,
        error_detail=None,
        final_url=f"{API_URL}/health",
        region="us-west-2",
        checked_at=datetime(2026, 12, 27, tzinfo=UTC),
    )

    CanaryMeter(environment="staging", enabled=True, stream=stream).record(result)

    line = stream.getvalue()
    document = json.loads(line)
    assert document["CanaryUp"] == value
    assert document["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [["Canary", "Environment"]]
    assert (document["Environment"], document["Canary"]) == ("staging", "api-health")
    assert SYSTEM_ORG_ID not in line
    assert CANARY_MONITOR_ID not in line


def test_the_canary_is_invisible_to_customers(
    provisioner: CanaryProvisioner,
    client: TestClient,
    create: Callable[..., dict[str, Any]],
    repository: MonitorRepository,
) -> None:
    """A customer's list, total and plan count hold only their own monitors."""
    provisioner.ensure()
    mine = create()

    page = client.get("/v1/monitors", headers=auth_headers(ORG_A)).json()

    assert [monitor["monitor_id"] for monitor in page["items"]] == [mine["monitor_id"]]
    assert page["total"] == 1
    assert repository.monitor_count(ORG_A) == 1
    assert client.get(f"/v1/monitors/{CANARY_MONITOR_ID}", headers=auth_headers(ORG_A)).status_code == 404
    assert status_page_repository(get_settings()).directory() == []


def test_the_canary_stores_only_what_a_monitor_needs(provisioner: CanaryProvisioner, table: Table) -> None:
    """The system org gets no member, key, sink or status page: only its monitor and its shard."""
    provisioner.ensure()

    items = table.scan()["Items"]

    assert {str(item["PK"]).split("#")[0] for item in items} == {"ORG", "SHARD"}
    assert sum(CANARY_MONITOR_ID in str(item["SK"]) for item in items) == 2
    assert not [item for item in items if any(word in str(item["SK"]) for word in ("SINK", "PAGE", "KEY", "USER"))]


@pytest.mark.parametrize("path", ["/v1/monitors", "/v1/alert-sinks", "/v1/status-pages", "/v1/incidents"])
def test_no_credential_can_act_in_the_system_org(client: TestClient, table: Table, path: str) -> None:
    """A credential bound to the reserved org is refused as one bound to no org."""
    _ = table
    response = client.get(path, headers=auth_headers(SYSTEM_ORG_ID))

    assert response.status_code == 403
    assert response.json()["error_code"] == "NO_ORGANIZATION"
