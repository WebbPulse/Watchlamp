"""Only the deploy pipeline's exact event ensures the canary; nothing public or scheduled can."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Final, get_args

import boto3
import pytest

import app.check_worker as worker_module
from app.check_worker import ENSURE_CANARY, SqsSecondPassQueue, handler
from app.domains.monitors.canary import CanaryError
from app.domains.monitors.models import IntervalSeconds
from app.domains.monitors.shards import EventBridgeShardScheduler, make_shard_id
from scripts.export_openapi import BACKEND_DIR

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table
    from mypy_boto3_scheduler import EventBridgeSchedulerClient
    from mypy_boto3_sqs import SQSClient

    from app.check_worker import BatchResponse, CanaryResponse, ShardEvent, SqsEvent

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
DEPLOY_WORKFLOW: Final = BACKEND_DIR.parent / ".github" / "workflows" / "deploy-backend.yml"
PAYLOAD: Final = json.dumps(ENSURE_CANARY)


class Calls:
    """What the entrypoint routed each event to.

    Attributes:
        ensured: How many times the canary was ensured.
        handled: The events the shard worker received.
    """

    def __init__(self) -> None:
        """Start with nothing routed."""
        self.ensured = 0
        self.handled: list[object] = []

    def ensure(self) -> CanaryResponse:
        """Count a canary request.

        Returns:
            An unchanged canary.
        """
        self.ensured += 1
        return {"canary": "unchanged"}

    async def handle(self, event: ShardEvent | SqsEvent) -> BatchResponse:
        """Record a shard or queue event.

        Args:
            event: The event.

        Returns:
            No failures.
        """
        self.handled.append(event)
        return {"batchItemFailures": []}


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    """Record what the entrypoint does instead of doing it.

    Args:
        monkeypatch: The attribute patcher.

    Returns:
        The recorded calls.
    """
    recorded = Calls()
    monkeypatch.setattr(worker_module, "ensure_canary", recorded.ensure)
    monkeypatch.setattr(worker_module, "default_worker", lambda: recorded)
    return recorded


def gateway_event(body: str, path: str, headers: dict[str, str]) -> dict[str, Any]:
    """Build the event API Gateway sends a Lambda for one HTTP request.

    Args:
        body: The request body.
        path: The request path.
        headers: The request headers.

    Returns:
        A payload format 2.0 event.
    """
    return {
        "version": "2.0",
        "routeKey": f"POST {path}",
        "rawPath": path,
        "rawQueryString": "action=ensure_canary",
        "queryStringParameters": {"action": "ensure_canary"},
        "headers": headers,
        "requestContext": {"http": {"method": "POST", "path": path}},
        "body": body,
        "isBase64Encoded": False,
    }


def test_the_exact_event_ensures_the_canary(calls: Calls) -> None:
    """The deploy pipeline's payload reaches the canary and not the shard worker."""
    event: Any = json.loads(PAYLOAD)

    assert handler(event, None) == {"canary": "unchanged"}
    assert (calls.ensured, calls.handled) == (1, [])


@pytest.mark.parametrize(
    "event",
    [
        {"action": "ensure_canary", "extra": 1},
        {"action": "ensure_canary", "shard_id": "60#0"},
        {"action": "ensure_canary", "Records": []},
        {"action": "ENSURE_CANARY"},
        {"action": ["ensure_canary"]},
        {"action": None},
    ],
)
def test_anything_but_the_exact_event_is_refused(calls: Calls, event: Any) -> None:
    """One more field or another value is an error, never a canary request."""
    with pytest.raises(ValueError, match="unsupported action"):
        handler(event, None)

    assert (calls.ensured, calls.handled) == (0, [])


@pytest.mark.parametrize("path", ["/", "/events", "/v1/monitors", "/ensure_canary"])
@pytest.mark.parametrize("headers", [{}, {"action": "ensure_canary"}, {"x-amz-invocation-type": "Event"}])
@pytest.mark.parametrize("body", [PAYLOAD, "", json.dumps({"body": PAYLOAD})])
def test_a_gateway_request_is_never_the_canary_event(
    calls: Calls, body: str, path: str, headers: dict[str, str]
) -> None:
    """Even if the gateway fronted this function, no body, path or header would match."""
    event: Any = gateway_event(body, path, headers)

    handler(event, None)

    assert calls.ensured == 0


@pytest.mark.parametrize("path", ["/", "/events", "/ensure_canary", "/v1/monitors"])
def test_the_public_api_cannot_ensure_the_canary(calls: Calls, client: TestClient, table: Table, path: str) -> None:
    """Posting the payload to the API stores nothing, even on the Lambda adapter's own event path."""
    client.post(path, content=PAYLOAD, headers={"content-type": "application/json"})

    assert calls.ensured == 0
    assert table.scan()["Count"] == 0


@pytest.mark.parametrize("interval_s", get_args(IntervalSeconds))
def test_no_schedule_payload_is_the_canary_event(calls: Calls, table: Table, interval_s: IntervalSeconds) -> None:
    """The input stored on every interval's schedule runs its shard."""
    _ = table
    client: EventBridgeSchedulerClient = boto3.client("scheduler")
    client.create_schedule_group(Name="checks")
    scheduler = EventBridgeShardScheduler(
        client=client,
        group="checks",
        target_arn="arn:aws:lambda:us-west-2:123456789012:function:check-worker:live",
        role_arn="arn:aws:iam::123456789012:role/check-scheduler",
    )
    shard_id = make_shard_id(interval_s, 0)
    scheduler.ensure(shard_id)
    name = client.list_schedules(GroupName="checks")["Schedules"][0].get("Name", "")
    event = json.loads(client.get_schedule(Name=name, GroupName="checks")["Target"].get("Input", ""))

    handler(event, None)

    assert (calls.ensured, calls.handled) == (0, [{"shard_id": shard_id}])


@pytest.mark.parametrize("body", [None, PAYLOAD], ids=["second-pass", "canary-payload"])
def test_no_queue_record_is_the_canary_event(calls: Calls, table: Table, body: str | None) -> None:
    """A queued message arrives inside a batch, whatever its body says."""
    _ = table
    sqs: SQSClient = boto3.client("sqs")
    url = sqs.create_queue(QueueName="second-pass")["QueueUrl"]
    if body is None:
        SqsSecondPassQueue(client=sqs, queue_url=url).enqueue("30#0")
        body = json.dumps({"shard_id": "30#0"})
    event: Any = {"Records": [{"messageId": "1", "eventSource": "aws:sqs", "body": body}]}

    handler(event, None)

    assert (calls.ensured, calls.handled) == (0, [event])


def test_a_canary_that_cannot_be_ensured_fails_the_invocation(aws_credentials: None) -> None:
    """The error reaches Lambda, which reports it to the deploy, instead of being logged and swallowed."""
    _ = aws_credentials
    event: Any = json.loads(PAYLOAD)

    with pytest.raises(CanaryError):
        handler(event, None)


def test_nothing_public_is_wired_to_the_check_worker() -> None:
    """The gateway integrates the API function only, and no function has a public URL."""
    gateway = (INFRA_DIR / "apigateway.tf").read_text(encoding="utf-8")
    integrations = re.search(r"^  integrations = \{\n(.*?)^  \}", gateway, re.MULTILINE | re.DOTALL)

    assert integrations is not None
    assert integrations[1].split() == ["api", "=", "module.api_lambda.http_api_integration"]
    assert "check_worker" not in gateway
    assert "/events" not in gateway
    assert all("aws_lambda_function_url" not in path.read_text(encoding="utf-8") for path in INFRA_DIR.glob("*.tf"))


def test_the_deploy_sends_exactly_the_event_the_worker_accepts() -> None:
    """The workflow's payload and the worker's constant cannot drift apart."""
    payloads = re.findall(r"'(\{\"action\".*?\})'", DEPLOY_WORKFLOW.read_text(encoding="utf-8"))

    assert [json.loads(payload) for payload in payloads] == [ENSURE_CANARY]
