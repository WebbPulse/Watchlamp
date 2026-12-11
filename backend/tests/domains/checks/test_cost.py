"""Per-invocation cost metrics as the EMF lines CloudWatch reads."""

from __future__ import annotations

import io
import json
from typing import TYPE_CHECKING

from app.domains.checks.cost import NAMESPACE, InvocationMeter, invocation_meter
from app.settings import get_settings

if TYPE_CHECKING:
    import pytest


def test_an_invocation_writes_its_checks_duration_and_gb_seconds() -> None:
    """One line carries every metric, dimensioned by environment and function."""
    stream = io.StringIO()
    meter = InvocationMeter(environment="staging", function="check-worker", memory_mb=512, enabled=True, stream=stream)

    meter.record(checks=40, duration_s=2.0)

    document = json.loads(stream.getvalue())
    assert {key: document[key] for key in ("Invocations", "Checks", "Duration", "GbSeconds")} == {
        "Invocations": 1.0,
        "Checks": 40.0,
        "Duration": 2000.0,
        "GbSeconds": 1.0,
    }
    assert (document["Environment"], document["Function"]) == ("staging", "check-worker")
    [directive] = document["_aws"]["CloudWatchMetrics"]
    assert directive["Namespace"] == NAMESPACE
    assert directive["Dimensions"] == [["Environment", "Function"]]


def test_outside_lambda_there_are_no_gb_seconds() -> None:
    """Without a configured memory only the duration is written."""
    stream = io.StringIO()
    meter = InvocationMeter(
        environment="staging", function="check-confirmer", memory_mb=None, enabled=True, stream=stream
    )

    meter.record(checks=1, duration_s=0.25)

    assert "GbSeconds" not in json.loads(stream.getvalue())


def test_the_meter_reads_the_lambda_memory_and_stays_off_under_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """The memory comes from the Lambda runtime, and tests never write metrics.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_MEMORY_SIZE", "256")

    meter = invocation_meter(get_settings(), "check-worker")

    assert (meter.memory_mb, meter.enabled) == (256, False)
    assert meter.record(checks=1, duration_s=1.0) is None
