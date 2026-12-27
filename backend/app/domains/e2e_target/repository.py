"""Switchable e2e targets on the single table, one short-lived row each.

A row names the org that made it, so no other org can flip or delete it, and expires within
`TARGET_LIFETIME`, so a run that dies before its cleanup leaves nothing serving.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal

from boto3.dynamodb.conditions import Attr
from webbpulse.dynamodb import ConditionFailed, Repository

from app.db import TABLE, TTL_ATTRIBUTE

if TYPE_CHECKING:
    from app.settings import Settings

type TargetStatus = Literal[200, 503]

TARGET_LIFETIME: Final = timedelta(hours=1)
"""How long a target answers after it was last written."""

TARGET_SK: Final = "META"
"""The sort key of a target's only row."""

ORG_ATTRIBUTE: Final = "org_id"
"""The attribute naming the org that made the target."""


def target_key(target_id: str) -> dict[str, str]:
    """Return the key of one target's row.

    Args:
        target_id: The target.

    Returns:
        The partition and sort key.
    """
    return {"PK": f"E2E_TARGET#{target_id}", "SK": TARGET_SK}


class E2ETargetRepository(Repository):
    """The targets the e2e suite switches."""

    logical_name = TABLE

    def status(self, target_id: str, now: datetime) -> TargetStatus | None:
        """Read what a target answers, consistently, so a flip shows on the next check.

        Args:
            target_id: The target.
            now: The current time, because DynamoDB deletes an expired row late.

        Returns:
            The status, or None when the target does not exist or has expired.
        """
        item = self.get(target_key(target_id), consistent=True)
        if item is None or int(item[TTL_ATTRIBUTE]) <= now.timestamp():
            return None
        return 200 if int(item["status"]) == 200 else 503  # noqa: PLR2004

    def switch(self, org_id: str, target_id: str, status: TargetStatus, now: datetime) -> bool:
        """Create a target, or change what one of the org's own answers.

        Args:
            org_id: The caller's org.
            target_id: The target.
            status: What it answers from now on.
            now: The current time, which its lifetime restarts from.

        Returns:
            False when another org made the target, which is then left alone.
        """
        item = {
            **target_key(target_id),
            ORG_ATTRIBUTE: org_id,
            "status": status,
            TTL_ATTRIBUTE: int((now + TARGET_LIFETIME).timestamp()),
        }
        try:
            self.put(item, condition=Attr("PK").not_exists() | Attr(ORG_ATTRIBUTE).eq(org_id))
        except ConditionFailed:
            return False
        return True

    def remove(self, org_id: str, target_id: str) -> bool:
        """Delete one of the org's own targets.

        Args:
            org_id: The caller's org.
            target_id: The target.

        Returns:
            False when the org has no such target.
        """
        try:
            self.delete(target_key(target_id), condition=Attr(ORG_ATTRIBUTE).eq(org_id))
        except ConditionFailed:
            return False
        return True


def e2e_target_repository(settings: Settings) -> E2ETargetRepository:
    """Return the target repository for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        The repository.
    """
    return E2ETargetRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def utc_now() -> datetime:
    """Return the current time.

    Returns:
        The time in UTC.
    """
    return datetime.now(UTC)
