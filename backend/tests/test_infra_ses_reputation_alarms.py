"""SES reputation alarms page before AWS reviews the account.

The alert configuration set suppresses nothing, so these account-wide alarms are what notices a
climbing bounce or complaint rate. AWS starts a review at 5% bounces or 0.1% complaints.
"""

from __future__ import annotations

import re
from typing import Final

import pytest

from scripts.export_openapi import BACKEND_DIR

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
ALARM_TOPIC: Final = "[module.alarms.sns_topic_arn]"


def _block(source: str, header: str) -> dict[str, str]:
    """Read the top-level arguments of one Terraform block.

    Args:
        source: The Terraform file's text.
        header: The block's header, up to its opening brace.

    Returns:
        Each single-line argument's raw expression by name.
    """
    match = re.search(rf"^{re.escape(header)} \{{\n(.*?)^\}}", source, re.MULTILINE | re.DOTALL)
    assert match, f"{header} is missing"
    return dict(re.findall(r"^  (\w+)\s*=\s*(.+?)\s*$", match.group(1), re.MULTILINE))


@pytest.mark.parametrize(
    ("resource", "metric", "threshold", "review_threshold"),
    [
        ("ses_bounce_rate", "Reputation.BounceRate", 0.02, 0.05),
        ("ses_complaint_rate", "Reputation.ComplaintRate", 0.0005, 0.001),
    ],
)
def test_the_reputation_alarm_fires_below_the_review_threshold(
    resource: str, metric: str, threshold: float, review_threshold: float
) -> None:
    """Each account-wide rate notifies the alarm topic, in every environment, before AWS acts."""
    source = (INFRA_DIR / "ses_reputation_alarms.tf").read_text(encoding="utf-8")
    alarm = _block(source, f'resource "aws_cloudwatch_metric_alarm" "{resource}"')

    assert alarm["namespace"] == '"AWS/SES"'
    assert alarm["metric_name"] == f'"{metric}"'
    assert float(alarm["threshold"]) == threshold
    assert threshold < review_threshold
    assert alarm["comparison_operator"] == '"GreaterThanOrEqualToThreshold"'
    assert alarm["treat_missing_data"] == '"notBreaching"'
    assert alarm["alarm_actions"] == ALARM_TOPIC
    assert "dimensions" not in alarm
    assert "count" not in alarm


def test_only_the_production_alarm_topic_emails_someone() -> None:
    """Production alarms reach an inbox, and staging alarms never do."""
    alarms = _block((INFRA_DIR / "alarms.tf").read_text(encoding="utf-8"), 'module "alarms"')

    assert re.fullmatch(r'var\.environment == "production" \? \["[^"@]+@[^"]+"\] : \[\]', alarms["notification_emails"])
