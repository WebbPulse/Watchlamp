"""Org-keyed storage for maintenance windows on the single table.

Each window is `ORG#<org>` / `MNT#<id>`, so a read or write can only reach the org it was
given, and every window the org holds is one query away for the suppression check.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import ConditionFailed, Repository
from webbpulse.listing import count_within_budget

from app.db import TABLE
from app.domains.maintenance.models import MaintenanceWindow

if TYPE_CHECKING:
    from collections.abc import Mapping

    from webbpulse.listing import ListTotal

    from app.settings import Settings

MAINTENANCE_PREFIX: Final = "MNT#"
INTEGER_ATTRIBUTES: Final = ("version",)
"""Numeric attributes DynamoDB hands back as `Decimal`, read back as integers."""


class MaintenanceConflictError(Exception):
    """A write lost a race: the window changed, vanished or already exists."""


def org_pk(org_id: str) -> str:
    """Return the partition key holding one org's items.

    Args:
        org_id: The org.

    Returns:
        The partition key.
    """
    return f"ORG#{org_id}"


def maintenance_key(org_id: str, maintenance_id: str) -> dict[str, str]:
    """Return the primary key of one window.

    Args:
        org_id: The org that owns it.
        maintenance_id: The window.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{MAINTENANCE_PREFIX}{maintenance_id}"}


def _to_item(window: MaintenanceWindow) -> dict[str, Any]:
    """Render a window as a table item.

    Args:
        window: The window.

    Returns:
        The item, keyed under the window's org.
    """
    item: dict[str, Any] = window.model_dump(mode="json")
    item.update(maintenance_key(window.org_id, window.maintenance_id))
    return item


def _from_item(item: Mapping[str, Any]) -> MaintenanceWindow:
    """Read a window back from a table item.

    Args:
        item: The stored item.

    Returns:
        The window.
    """
    fields = {name: value for name, value in item.items() if name in MaintenanceWindow.model_fields}
    for name in INTEGER_ATTRIBUTES:
        fields[name] = int(item[name])
    return MaintenanceWindow.model_validate(fields)


class MaintenanceRepository(Repository):
    """Maintenance windows, on the single table."""

    logical_name = TABLE

    def find(self, org_id: str, maintenance_id: str) -> MaintenanceWindow | None:
        """Read one of the org's windows.

        Args:
            org_id: The org.
            maintenance_id: The window.

        Returns:
            The window, or None when the org holds no window by that id.
        """
        item = self.get(maintenance_key(org_id, maintenance_id), consistent=True)
        return _from_item(item) if item is not None else None

    def list_page(
        self, org_id: str, *, limit: int, start_key: dict[str, Any] | None
    ) -> tuple[list[MaintenanceWindow], dict[str, Any] | None]:
        """Read one page of the org's windows, newest first.

        Args:
            org_id: The org.
            limit: The most windows to return.
            start_key: Where the previous page stopped, or None for the first page.

        Returns:
            The windows and the key to resume after, None when there are no more.
        """
        page = self.query(
            Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(MAINTENANCE_PREFIX),
            limit=limit,
            start_key=start_key,
            ascending=False,
        )
        return [_from_item(item) for item in page.items], page.last_evaluated_key

    def total(self, org_id: str) -> ListTotal:
        """Count the org's maintenance windows, within the shared page budget.

        A bounded `Select=COUNT` query on the list's own key condition, so it is exact for
        any list the budget reaches the end of and a lower bound past it.

        Args:
            org_id: The org.

        Returns:
            The count, exact when every page was read and a lower bound otherwise.
        """
        return count_within_budget(
            self.count_pages(Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(MAINTENANCE_PREFIX))
        )

    def all_for(self, org_id: str) -> list[MaintenanceWindow]:
        """Read every window the org holds, for the suppression check.

        Args:
            org_id: The org.

        Returns:
            The windows, oldest first.
        """
        windows = self.query_pages(Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(MAINTENANCE_PREFIX))
        items = self.iter_all(windows, reason="completeness-check")
        return [_from_item(item) for item in items]

    def create(self, window: MaintenanceWindow) -> None:
        """Store a new window.

        Args:
            window: The window.

        Raises:
            MaintenanceConflictError: When a window with that id already exists.
        """
        try:
            self.put(_to_item(window), condition=Attr("PK").not_exists())
        except ConditionFailed as error:
            raise MaintenanceConflictError from error

    def replace(self, window: MaintenanceWindow, *, expected_version: int) -> None:
        """Overwrite a window only if it still carries the version the caller read.

        Args:
            window: The window's new state, carrying its next version.
            expected_version: The version the caller's change was based on.

        Raises:
            MaintenanceConflictError: When the stored version differs or the window is gone.
        """
        try:
            self.put(_to_item(window), condition=Attr("version").eq(expected_version))
        except ConditionFailed as error:
            raise MaintenanceConflictError from error

    def remove(self, org_id: str, maintenance_id: str) -> bool:
        """Delete one of the org's windows.

        Args:
            org_id: The org.
            maintenance_id: The window.

        Returns:
            True when the window existed and was deleted, False when it was absent.
        """
        try:
            self.delete(maintenance_key(org_id, maintenance_id), condition=Attr("PK").exists())
        except ConditionFailed:
            return False
        return True


def maintenance_repository(settings: Settings) -> MaintenanceRepository:
    """Return the maintenance repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return MaintenanceRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
