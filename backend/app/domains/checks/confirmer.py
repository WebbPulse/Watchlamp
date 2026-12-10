"""The second-region confirmer: re-run a failing check on a Lambda in another region.

Only an `up -> failing` transition asks for a confirmation, so healthy checks never cross
regions. The check worker invokes the confirmer function synchronously with the check and
gets its `CheckResult` back, which the engine applies as the confirmation at once.

The engine leaves a monitor `failing` until a confirmation arrives, so a confirmer that
cannot answer must not leave it there. When the invoke fails or answers with something
that is not a result, the check is re-run from the primary region instead: a broken
confirmer costs the false-positive filter, never the alert.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, ConfigDict, ValidationError

from app.domains.checks.models import CheckConfig, CheckResult

if TYPE_CHECKING:
    from app.domains.incidents.engine import CheckRunner, MonitoredCheck
    from app.domains.incidents.models import RequestConfirmation

logger = logging.getLogger(__name__)

INVOKE_OVERHEAD_S: Final = 15.0
"""Seconds allowed on top of the check's own timeout for the invoke round trip."""

CONNECT_TIMEOUT_S: Final = 5.0
ARN_REGION_INDEX: Final = 3


class ConfirmerError(Exception):
    """The confirmer function raised instead of answering."""


class ConfirmRequest(BaseModel):
    """What the check worker sends the confirmer: the one check to re-run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    check: CheckConfig


class LambdaInvoker(Protocol):
    """Invokes a Lambda function synchronously."""

    def invoke(self, function_arn: str, payload: bytes, timeout_s: float) -> bytes:
        """Invoke the function and return what it answered.

        Args:
            function_arn: The function or alias.
            payload: The JSON event.
            timeout_s: The most seconds to wait for the answer.

        Returns:
            The function's JSON answer.
        """
        ...


def arn_region(function_arn: str) -> str:
    """Read the region a Lambda ARN names.

    Args:
        function_arn: The function or alias ARN.

    Returns:
        The region.

    Raises:
        ValueError: When the value is not a Lambda ARN.
    """
    parts = function_arn.split(":")
    if len(parts) <= ARN_REGION_INDEX or parts[:3] != ["arn", "aws", "lambda"]:
        msg = f"not a Lambda ARN: {function_arn!r}"
        raise ValueError(msg)
    return parts[ARN_REGION_INDEX]


@dataclass(frozen=True, slots=True)
class BotoLambdaInvoker:
    """Invokes through boto3 in the function's own region, without retries.

    Attributes:
        region: The region the function lives in.
    """

    region: str

    def invoke(self, function_arn: str, payload: bytes, timeout_s: float) -> bytes:
        """Invoke the function and return what it answered.

        Args:
            function_arn: The function or alias.
            payload: The JSON event.
            timeout_s: The most seconds to wait for the answer.

        Returns:
            The function's JSON answer.

        Raises:
            ConfirmerError: When the function raised.
        """
        config = Config(connect_timeout=CONNECT_TIMEOUT_S, read_timeout=timeout_s, retries={"total_max_attempts": 1})
        client = boto3.client("lambda", region_name=self.region, config=config)
        response = client.invoke(FunctionName=function_arn, InvocationType="RequestResponse", Payload=payload)
        body = response["Payload"].read()
        if "FunctionError" in response:
            raise ConfirmerError(response["FunctionError"])
        return body


@dataclass(frozen=True, slots=True)
class LambdaConfirmer:
    """Confirms a failure by invoking the check on the second region's function.

    Attributes:
        invoker: Invokes the confirmer function.
        function_arn: The confirmer function's alias.
        fallback: Re-runs the check from the primary region when the confirmer cannot answer.
    """

    invoker: LambdaInvoker
    function_arn: str
    fallback: CheckRunner

    async def confirm(self, target: MonitoredCheck, request: RequestConfirmation) -> CheckResult | None:
        """Re-run the failing check in the second region and return its result.

        Args:
            target: The monitor whose check failed.
            request: The confirmation request.

        Returns:
            The second region's result, or the primary's re-run when it could not answer.
        """
        del request
        payload = ConfirmRequest(check=target.check).model_dump_json().encode()
        timeout_s = target.check.timeout_ms / 1000 + INVOKE_OVERHEAD_S
        try:
            answer = await asyncio.to_thread(self.invoker.invoke, self.function_arn, payload, timeout_s)
            return CheckResult.model_validate_json(answer)
        except (BotoCoreError, ClientError, ConfirmerError, ValidationError):
            logger.warning(
                "second-region confirmation failed for monitor %s; re-running it in the primary region",
                target.monitor_id,
                exc_info=True,
            )
            return await self.fallback.check(target.check)
