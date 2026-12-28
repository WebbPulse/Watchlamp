"""Org-keyed storage for incidents, their updates and each monitor's incident state.

An incident lives in its org's partition, `ORG#<org>` / `INC#<id>`. Its updates live in a
partition of their own, `ORG#<org>#INC#<id>` / `UPD#<posted_at>#<update_id>`, so reading an
incident's timeline is one query in time order, and the org still leads every key this
repository builds, so a read or write can only reach the org it was given.

The state machine's view of each monitor lives beside the org's incidents, `ORG#<org>` /
`MST#<monitor>`, versioned so that the state and the incident it opens or resolves are
written in one transaction, and a writer that read a stale state loses instead of opening a
second incident.

Each incident is also stored whole as a list entry, `ORG#<org>#INCS#<open or resolved>` /
`<started_at>#<id>`, so one state's list is a partition of its own in the order the incidents
started. The entry is written in the same transaction as the incident, and resolving moves it
from one partition to the other, so an entry never disagrees with its incident.
"""

from __future__ import annotations

from datetime import UTC
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import Repository, TransactionCanceled
from webbpulse.listing import count_within_budget

from app.db import TABLE
from app.domains.incidents.models import MonitorState
from app.domains.incidents.records import Incident, IncidentUpdate

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from datetime import datetime

    from boto3.dynamodb.conditions import ConditionBase
    from webbpulse.listing import ListTotal

    from app.domains.incidents.listing import IncidentFilter, IncidentState
    from app.settings import Settings

INCIDENT_PREFIX: Final = "INC#"
UPDATE_PREFIX: Final = "UPD#"
STATE_PREFIX: Final = "MST#"
LIST_SEGMENT: Final = "INCS#"
STATE_ATTRIBUTE: Final = "state_json"
STATE_CONDITIONS: Final[Mapping[IncidentState, ConditionBase]] = {
    "open": Attr("resolved_at").not_exists(),
    "resolved": Attr("resolved_at").exists(),
}
"""What an open and a resolved incident's item looks like: only a resolved one has `resolved_at`."""
INTEGER_ATTRIBUTES: Final = ("version",)
"""Numeric attributes DynamoDB hands back as `Decimal`, read back as integers."""


class IncidentConflictError(Exception):
    """A write lost a race: the incident or monitor state changed, vanished or already exists."""


class StoredMonitorState(NamedTuple):
    """A monitor's incident state and the version it was read at.

    Attributes:
        state: The state machine's view of the monitor.
        version: The stored version, 0 when nothing has been stored yet.
    """

    state: MonitorState
    version: int


def org_pk(org_id: str) -> str:
    """Return the partition key holding one org's incidents.

    Args:
        org_id: The org.

    Returns:
        The partition key.
    """
    return f"ORG#{org_id}"


def incident_key(org_id: str, incident_id: str) -> dict[str, str]:
    """Return the primary key of one incident.

    Args:
        org_id: The org that owns it.
        incident_id: The incident.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{INCIDENT_PREFIX}{incident_id}"}


def updates_pk(org_id: str, incident_id: str) -> str:
    """Return the partition key holding one incident's updates.

    Args:
        org_id: The org that owns the incident.
        incident_id: The incident.

    Returns:
        The partition key.
    """
    return f"{org_pk(org_id)}#{INCIDENT_PREFIX}{incident_id}"


def update_key(update: IncidentUpdate) -> dict[str, str]:
    """Return the primary key of one update, ordered by when it was posted.

    Args:
        update: The update.

    Returns:
        The `PK` and `SK` pair.
    """
    posted = update.posted_at.isoformat(timespec="microseconds")
    return {
        "PK": updates_pk(update.org_id, update.incident_id),
        "SK": f"{UPDATE_PREFIX}{posted}#{update.update_id}",
    }


def monitor_state_key(org_id: str, monitor_id: str) -> dict[str, str]:
    """Return the primary key of one monitor's incident state.

    Args:
        org_id: The org that owns the monitor.
        monitor_id: The monitor.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{STATE_PREFIX}{monitor_id}"}


def list_pk(org_id: str, state: IncidentState) -> str:
    """Return the partition key holding the list entries of an org's open or resolved incidents.

    Args:
        org_id: The org that owns the incidents.
        state: Which of its lists.

    Returns:
        The partition key.
    """
    return f"{org_pk(org_id)}#{LIST_SEGMENT}{state}"


def list_entry_key(org_id: str, state: IncidentState, started_at: datetime, incident_id: str) -> dict[str, str]:
    """Return the primary key of an incident's list entry, ordered by when it started.

    Args:
        org_id: The org that owns the incident.
        state: The list the entry is in.
        started_at: When the incident started.
        incident_id: The incident, which breaks ties between equal starts.

    Returns:
        The `PK` and `SK` pair.
    """
    started = started_at.astimezone(UTC).isoformat(timespec="microseconds")
    return {"PK": list_pk(org_id, state), "SK": f"{started}#{incident_id}"}


def _incident_item(incident: Incident) -> dict[str, Any]:
    """Render an incident as a table item.

    Args:
        incident: The incident.

    Returns:
        The item, keyed under the incident's org.
    """
    item: dict[str, Any] = incident.model_dump(mode="json", exclude_none=True)
    item.update(incident_key(incident.org_id, incident.incident_id))
    return item


def _incident_from_item(item: Mapping[str, Any]) -> Incident:
    """Read an incident back from a table item.

    Args:
        item: The stored item.

    Returns:
        The incident.
    """
    fields = {name: value for name, value in item.items() if name in Incident.model_fields}
    for name in INTEGER_ATTRIBUTES:
        fields[name] = int(item[name])
    fields.setdefault("monitor_id", None)
    fields.setdefault("resolved_at", None)
    return Incident.model_validate(fields)


def _update_item(update: IncidentUpdate) -> dict[str, Any]:
    """Render an update as a table item.

    Args:
        update: The update.

    Returns:
        The item, keyed under its incident's update partition.
    """
    item: dict[str, Any] = update.model_dump(mode="json")
    item.update(update_key(update))
    return item


def _update_from_item(item: Mapping[str, Any]) -> IncidentUpdate:
    """Read an update back from a table item.

    Args:
        item: The stored item.

    Returns:
        The update.
    """
    fields = {name: value for name, value in item.items() if name in IncidentUpdate.model_fields}
    return IncidentUpdate.model_validate(fields)


class IncidentRepository(Repository):
    """Incidents and their updates, on the single table."""

    logical_name = TABLE

    def find(self, org_id: str, incident_id: str) -> Incident | None:
        """Read one of the org's incidents.

        Args:
            org_id: The org.
            incident_id: The incident.

        Returns:
            The incident, or None when the org holds no incident by that id.
        """
        item = self.get(incident_key(org_id, incident_id), consistent=True)
        return _incident_from_item(item) if item is not None else None

    def list_page(
        self, org_id: str, *, limit: int, start_key: dict[str, Any] | None
    ) -> tuple[list[Incident], dict[str, Any] | None]:
        """Read one page of the org's incidents, newest id first.

        Args:
            org_id: The org.
            limit: The most incidents to return.
            start_key: Where the previous page stopped, or None for the first page.

        Returns:
            The incidents and the key to resume after, None when there are no more.
        """
        page = self.query(
            Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(INCIDENT_PREFIX),
            limit=limit,
            start_key=start_key,
            ascending=False,
        )
        return [_incident_from_item(item) for item in page.items], page.last_evaluated_key

    def matching(self, org_id: str, wanted: IncidentFilter) -> list[Incident]:
        """Read every one of the org's incidents a filter matches.

        The monitor filter is part of the key condition, since a monitor incident's id leads
        with its monitor. The state filter drops items after they are read, so it saves
        transfer and not read units.

        Args:
            org_id: The org.
            wanted: Which incidents to read.

        Returns:
            The incidents, in key order.
        """
        prefix = INCIDENT_PREFIX if wanted.monitor_id is None else f"{INCIDENT_PREFIX}{wanted.monitor_id}-"
        options = {"filter_expression": STATE_CONDITIONS[wanted.state]} if wanted.state is not None else {}
        pages = self.query_pages(
            Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(prefix), page_size=None, consistent=True, **options
        )
        incidents = (_incident_from_item(item) for item in self.iter_all(pages, reason="completeness-check"))
        return [
            incident for incident in incidents if wanted.monitor_id is None or incident.monitor_id == wanted.monitor_id
        ]

    def updates_page(
        self, org_id: str, incident_id: str, *, limit: int, start_key: dict[str, Any] | None
    ) -> tuple[list[IncidentUpdate], dict[str, Any] | None]:
        """Read one page of an incident's updates, newest first.

        Args:
            org_id: The org.
            incident_id: The incident.
            limit: The most updates to return.
            start_key: Where the previous page stopped, or None for the first page.

        Returns:
            The updates and the key to resume after, None when there are no more.
        """
        page = self.query(
            Key("PK").eq(updates_pk(org_id, incident_id)) & Key("SK").begins_with(UPDATE_PREFIX),
            limit=limit,
            start_key=start_key,
            ascending=False,
        )
        return [_update_from_item(item) for item in page.items], page.last_evaluated_key

    def updates_total(self, org_id: str, incident_id: str) -> ListTotal:
        """Count an incident's updates, within the shared page budget.

        A bounded `Select=COUNT` query on the list's own key condition, so it is exact for
        any list the budget reaches the end of and a lower bound past it.

        Args:
            org_id: The org.
            incident_id: The incident.

        Returns:
            The count, exact when every page was read and a lower bound otherwise.
        """
        return count_within_budget(
            self.count_pages(Key("PK").eq(updates_pk(org_id, incident_id)) & Key("SK").begins_with(UPDATE_PREFIX))
        )

    def monitor_state(self, org_id: str, monitor_id: str) -> StoredMonitorState:
        """Read a monitor's incident state, or its initial state when none is stored.

        Args:
            org_id: The org.
            monitor_id: The monitor.

        Returns:
            The state and its version, version 0 for the initial state.
        """
        item = self.get(monitor_state_key(org_id, monitor_id), consistent=True)
        if item is None:
            return StoredMonitorState(state=MonitorState(org_id=org_id, monitor_id=monitor_id), version=0)
        return StoredMonitorState(
            state=MonitorState.model_validate_json(str(item[STATE_ATTRIBUTE])),
            version=int(item["version"]),
        )

    def monitor_states(self, org_id: str, monitor_ids: Iterable[str]) -> dict[str, MonitorState]:
        """Read the incident state of the given monitors, for each that has one stored.

        A consistent `BatchGetItem` over exactly those monitors' keys, so its cost is bounded
        by the monitors asked for and never by states other monitors left behind. The shared
        repository splits it into batches of 100 and retries unprocessed keys.

        Args:
            org_id: The org.
            monitor_ids: The monitors.

        Returns:
            Each stored state by monitor id.
        """
        keys = [monitor_state_key(org_id, monitor_id) for monitor_id in monitor_ids]
        states = (
            MonitorState.model_validate_json(str(item[STATE_ATTRIBUTE]))
            for item in self.batch_get(keys, consistent=True)
        )
        return {state.monitor_id: state for state in states}

    def state_action(self, state: MonitorState, *, expected_version: int) -> dict[str, Any]:
        """Build the write of a monitor's next state, if it is still at the version read.

        Args:
            state: The monitor's next state.
            expected_version: The version it was read at, 0 when none was stored.

        Returns:
            The transaction action, which stores the state at `expected_version + 1`.
        """
        item: dict[str, Any] = {
            **monitor_state_key(state.org_id, state.monitor_id),
            STATE_ATTRIBUTE: state.model_dump_json(),
            "version": expected_version + 1,
        }
        condition = "attribute_not_exists(PK)" if expected_version == 0 else Attr("version").eq(expected_version)
        return self.put_action(item, condition=condition)

    def list_entry_actions(self, incident: Incident) -> list[dict[str, Any]]:
        """Build the writes that put an incident in the list its state belongs to.

        Args:
            incident: The incident as it is about to be stored.

        Returns:
            The transaction actions: the entry's write and, for a resolved incident, the
            removal of its open entry.
        """
        state: IncidentState = "open" if incident.resolved_at is None else "resolved"
        entry = {
            **_incident_item(incident),
            **list_entry_key(incident.org_id, state, incident.started_at, incident.incident_id),
        }
        actions = [self.put_action(entry)]
        if state == "resolved":
            actions.append(
                self.delete_action(list_entry_key(incident.org_id, "open", incident.started_at, incident.incident_id))
            )
        return actions

    def create_actions(self, incident: Incident, first_update: IncidentUpdate) -> list[dict[str, Any]]:
        """Build the writes of a new incident, its list entry and its first update.

        Args:
            incident: The incident.
            first_update: Its first update.

        Returns:
            The transaction actions, which fail when either already exists.
        """
        return [
            self.put_action(_incident_item(incident), condition="attribute_not_exists(PK)"),
            *self.list_entry_actions(incident),
            self.put_action(_update_item(first_update), condition="attribute_not_exists(PK)"),
        ]

    def post_actions(
        self, incident: Incident, update: IncidentUpdate, *, expected_version: int
    ) -> list[dict[str, Any]]:
        """Build the writes of an update, the incident's next state and its list entry.

        Args:
            incident: The incident's next state, carrying its next version.
            update: The update to store.
            expected_version: The version the update was based on.

        Returns:
            The transaction actions, which fail when the stored version differs.
        """
        return [
            self.put_action(_incident_item(incident), condition=Attr("version").eq(expected_version)),
            *self.list_entry_actions(incident),
            self.put_action(_update_item(update), condition="attribute_not_exists(PK)"),
        ]

    def commit(self, actions: Sequence[dict[str, Any]]) -> None:
        """Write a set of actions in one transaction.

        Args:
            actions: The actions, from this repository's action builders.

        Raises:
            IncidentConflictError: When any action's condition failed.
        """
        try:
            self.transact_write(actions)
        except TransactionCanceled as error:
            if error.conditional_check_failed:
                raise IncidentConflictError from error
            raise

    def create(self, incident: Incident, first_update: IncidentUpdate) -> None:
        """Store a new incident and its first update together.

        Args:
            incident: The incident.
            first_update: Its first update.

        Raises:
            IncidentConflictError: When an incident with that id already exists.
        """
        self.commit(self.create_actions(incident, first_update))

    def post(
        self,
        incident: Incident,
        update: IncidentUpdate,
        *,
        expected_version: int,
        monitor_state: StoredMonitorState | None = None,
    ) -> None:
        """Store an update and the incident's next state, if it is still at the version read.

        Args:
            incident: The incident's next state, carrying its next version.
            update: The update to store.
            expected_version: The version the update was based on.
            monitor_state: A monitor state to write in the same transaction, with the version
                it was read at, or None to leave the monitor alone.

        Raises:
            IncidentConflictError: When the stored incident or monitor state version differs,
                or the incident is gone.
        """
        actions = self.post_actions(incident, update, expected_version=expected_version)
        if monitor_state is not None:
            actions.append(self.state_action(monitor_state.state, expected_version=monitor_state.version))
        self.commit(actions)


def incident_repository(settings: Settings) -> IncidentRepository:
    """Return the incident repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return IncidentRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
