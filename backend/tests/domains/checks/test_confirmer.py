"""The second-region Lambda confirmer, and its fallback when the confirmer cannot answer."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from botocore.exceptions import EndpointConnectionError

from app.domains.checks.confirmer import ConfirmerError, LambdaConfirmer, arn_region
from app.domains.checks.models import CheckConfig, CheckResult, Outcome, Timings
from app.domains.incidents.engine import MonitoredCheck
from app.domains.incidents.models import RequestConfirmation

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.anyio

CONFIRMER_ARN = "arn:aws:lambda:us-east-1:123456789012:function:watchlamp-test-check-confirmer:live"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CHECK = CheckConfig.model_validate({"url": "https://example.com/", "headers": {"Authorization": "Bearer s3cret"}})
TARGET = MonitoredCheck(org_id="org-a", monitor_id="mon-1", threshold=2, check=CHECK)
REQUEST = RequestConfirmation(monitor_id="mon-1", failed_region="us-west-2", observed_at=T0)


@pytest.fixture
def anyio_backend() -> str:
    """Run the async tests on asyncio only, the runtime the Lambda uses.

    Returns:
        The AnyIO backend name.
    """
    return "asyncio"


def result(outcome: Outcome, region: str) -> CheckResult:
    """Build a check result.

    Args:
        outcome: The outcome.
        region: The region it ran from.

    Returns:
        The result.
    """
    return CheckResult(
        outcome=outcome,
        status_code=200 if outcome == "up" else 503,
        latency_ms=10.0,
        timings=Timings(),
        error_kind=None if outcome == "up" else "status_mismatch",
        error_detail=None,
        final_url="https://example.com/",
        region=region,
        checked_at=T0,
    )


class ScriptedInvoker:
    """Answers each invoke with a scripted reply, recording what it was sent.

    Attributes:
        reply: Returns the answer, or raises, for a payload.
        calls: The function, payload and timeout of each invoke.
    """

    def __init__(self, reply: Callable[[bytes], bytes]) -> None:
        """Answer with a scripted reply.

        Args:
            reply: Returns the answer, or raises, for a payload.
        """
        self.reply = reply
        self.calls: list[tuple[str, bytes, float]] = []

    def invoke(self, function_arn: str, payload: bytes, timeout_s: float) -> bytes:
        """Record the invoke and answer it.

        Args:
            function_arn: The function.
            payload: The event.
            timeout_s: The most seconds to wait.

        Returns:
            The scripted answer.
        """
        self.calls.append((function_arn, payload, timeout_s))
        return self.reply(payload)


class RecordingRunner:
    """A primary-region check runner that records each check it reruns.

    Attributes:
        checks: The checks rerun.
    """

    def __init__(self) -> None:
        """Start with no reruns."""
        self.checks: list[CheckConfig] = []

    async def check(self, config: CheckConfig) -> CheckResult:
        """Record the rerun and report the check down from the primary region.

        Args:
            config: The check.

        Returns:
            A down result from the primary region.
        """
        self.checks.append(config)
        return result("down", "us-west-2")


def raising(error: Exception) -> Callable[[bytes], bytes]:
    """Return a reply that raises.

    Args:
        error: The error to raise.

    Returns:
        The reply.
    """

    def reply(payload: bytes) -> bytes:
        """Raise the error.

        Args:
            payload: The event, unused.

        Raises:
            Exception: Always, the given error.
        """
        del payload
        raise error

    return reply


async def test_the_second_regions_answer_is_the_confirmation() -> None:
    """The confirmer sends the check with its headers and returns the second region's result."""
    answer = result("up", "us-east-1")
    invoker = ScriptedInvoker(lambda _payload: answer.model_dump_json().encode())
    fallback = RecordingRunner()

    confirmation = await LambdaConfirmer(invoker, CONFIRMER_ARN, fallback).confirm(TARGET, REQUEST)

    assert confirmation == answer
    assert fallback.checks == []
    [(function_arn, payload, timeout_s)] = invoker.calls
    assert function_arn == CONFIRMER_ARN
    assert CheckConfig.model_validate(json.loads(payload)["check"]) == CHECK
    assert timeout_s > CHECK.timeout_ms / 1000


@pytest.mark.parametrize(
    "reply",
    [
        raising(ConfirmerError("Unhandled")),
        raising(EndpointConnectionError(endpoint_url="https://lambda.us-east-1.amazonaws.com")),
        lambda _payload: b'{"errorMessage": "Task timed out"}',
    ],
    ids=["function-error", "unreachable", "not-a-result"],
)
async def test_a_confirmer_that_cannot_answer_falls_back_to_the_primary(reply: Callable[[bytes], bytes]) -> None:
    """When the second region cannot answer, the check is rerun in the primary so alerts still flow."""
    fallback = RecordingRunner()

    confirmation = await LambdaConfirmer(ScriptedInvoker(reply), CONFIRMER_ARN, fallback).confirm(TARGET, REQUEST)

    assert confirmation is not None
    assert (confirmation.outcome, confirmation.region) == ("down", "us-west-2")
    assert fallback.checks == [CHECK]


def test_arn_region_reads_the_region_of_a_lambda_arn() -> None:
    """The confirmer's client is built in the region its ARN names."""
    assert arn_region(CONFIRMER_ARN) == "us-east-1"
    with pytest.raises(ValueError, match="not a Lambda ARN"):
        arn_region("arn:aws:sqs:us-east-1:123456789012:queue")
