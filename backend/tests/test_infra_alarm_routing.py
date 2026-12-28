"""Every CloudWatch alarm notifies the alarm topic, so none changes state unheard."""

from __future__ import annotations

import re
from typing import Final

from scripts.export_openapi import BACKEND_DIR

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
ALARM_BLOCK: Final = re.compile(
    r'^resource "aws_cloudwatch_metric_alarm" "(\w+)" \{\n(.*?)^\}', re.MULTILINE | re.DOTALL
)
TOPIC_ACTION: Final = r"^  {argument}\s*=\s*\[module\.alarms\.sns_topic_arn\]$"


def _alarms() -> dict[str, str]:
    """Collect the alarms the Terraform root declares itself.

    Returns:
        Each alarm's block body by resource name.
    """
    return {
        name: body
        for path in sorted(INFRA_DIR.glob("*.tf"))
        for name, body in ALARM_BLOCK.findall(path.read_text(encoding="utf-8"))
    }


def test_every_alarm_notifies_the_alarm_topic() -> None:
    """Each alarm publishes both when it fires and when it recovers."""
    alarms = _alarms()

    assert {"alert_dead_letters", "email_feedback_dead_letters"} <= alarms.keys()
    unrouted = [
        name
        for name, body in alarms.items()
        for argument in ("alarm_actions", "ok_actions")
        if not re.search(TOPIC_ACTION.format(argument=argument), body, re.MULTILINE)
    ]
    assert unrouted == []
