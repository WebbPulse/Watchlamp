"""Per-invocation cost metrics for the check functions, as CloudWatch Embedded Metric Format.

Every check worker and confirmer invocation writes one EMF line to the namespace
`Watchlamp/Checks`, dimensioned by environment and function: `Invocations` (always 1),
`Checks` (the monitors it checked), `Duration` in milliseconds and `GbSeconds`, the
duration times the function's memory. Lambda bills GB-seconds and requests, so a month's
cost per check is `(sum(GbSeconds) * GB-second price + sum(Invocations) * request price) /
sum(Checks)`. The metrics cost a log line each and need no `PutMetricData` permission.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from webbpulse.metrics import emit, metrics_enabled_from_env

if TYPE_CHECKING:
    from typing import TextIO

    from app.settings import Settings

NAMESPACE: Final = "Watchlamp/Checks"
MEMORY_ENV: Final = "AWS_LAMBDA_FUNCTION_MEMORY_SIZE"
MB_PER_GB: Final = 1024
MS_PER_S: Final = 1000

CheckFunction = Literal["check-worker", "check-confirmer"]


@dataclass(frozen=True, slots=True)
class InvocationMeter:
    """Records what one check function invocation used.

    Attributes:
        environment: The deployment environment, a metric dimension.
        function: The function, a metric dimension.
        memory_mb: The function's configured memory, None where it is not a Lambda.
        enabled: Whether metrics are written at all.
        stream: Where the EMF line goes; stdout when None.
    """

    environment: str
    function: CheckFunction
    memory_mb: int | None
    enabled: bool
    stream: TextIO | None = None

    def record(self, *, checks: int, duration_s: float) -> str | None:
        """Write one invocation's metrics.

        Args:
            checks: The monitors the invocation checked.
            duration_s: How long it ran, in seconds.

        Returns:
            The EMF line written, or None when metrics are off.
        """
        metrics: dict[str, tuple[float, str]] = {
            "Invocations": (1, "Count"),
            "Checks": (checks, "Count"),
            "Duration": (duration_s * MS_PER_S, "Milliseconds"),
        }
        if self.memory_mb is not None:
            metrics["GbSeconds"] = (duration_s * self.memory_mb / MB_PER_GB, "None")
        return emit(
            namespace=NAMESPACE,
            metrics=metrics,
            dimensions={"Environment": self.environment, "Function": self.function},
            enabled=self.enabled,
            stream=self.stream,
        )


def _memory_mb() -> int | None:
    """Read the function's configured memory from the Lambda runtime's environment.

    Returns:
        The memory in MB, or None outside Lambda.
    """
    value = os.environ.get(MEMORY_ENV, "")
    return int(value) if value.isdigit() else None


def invocation_meter(settings: Settings, function: CheckFunction) -> InvocationMeter:
    """Return the meter for one check function under the given settings.

    Args:
        settings: The settings naming the environment.
        function: The function being metered.

    Returns:
        A meter that writes only in staging and production, never under test.
    """
    return InvocationMeter(
        environment=settings.environment,
        function=function,
        memory_mb=_memory_mb(),
        enabled=metrics_enabled_from_env(settings.environment),
    )
