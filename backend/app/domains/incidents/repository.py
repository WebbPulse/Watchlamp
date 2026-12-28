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

A resolved incident is stored once more by when it was resolved, `ORG#<org>#INCS#ended` /
`<resolved_at>#<id>`, so the recently resolved ones are one range however long ago they
started. A resolved incident takes no more updates, so that entry is written once.
"""

from __future__ import annotations

from datetime import UTC
from functools import partial
from itertools import batched
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import (
    TRANSACT_WRITE_LIMIT,
    InvalidStartKey,
    Repository,
    TransactionCanceled,
    retry_transaction,
)
from webbpulse.listing import ListTotal, count_within_budget

from app.db import TABLE
from app.domains.incidents.listing import UpdatePosition, newest_first
from app.domains.incidents.models import MonitorState
from app.domains.incidents.records import Incident, IncidentUpdate

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from datetime import datetime

    from boto3.dynamodb.conditions import ConditionBase

    from app.domains.incidents.listing import IncidentFilter, IncidentPosition, IncidentSlice, IncidentState
    from app.settings import Settings

INCIDENT_PREFIX: Final = "INC#"
UPDATE_PREFIX: Final = "UPD#"
STATE_PREFIX: Final = "MST#"
LIST_SEGMENT: Final = "INCS#"
ENDED_LIST: Final = "ended"
STATE_ATTRIBUTE: Final = "state_json"
LIST_FILLED_KEY: Final = "INCLIST2"
"""The sort key of the marker that an org's older incidents all have every list entry.

Renamed when resolved incidents gained their entry by resolution time, so an org filled in
before that is filled in once more."""
FILL_ACTIONS_PER_INCIDENT: Final = 4
"""The most actions that filling in one incident takes: its version check and its list entry writes."""
FILL_BATCH_SIZE: Final = TRANSACT_WRITE_LIMIT // FILL_ACTIONS_PER_INCIDENT
"""Incidents filled in per transaction, as many as always fit in one."""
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


def update_key(org_id: str, incident_id: str, position: UpdatePosition) -> dict[str, str]:
    """Return the primary key of one update, ordered by when it was posted.

    Args:
        org_id: The org that owns the incident.
        incident_id: The incident.
        position: Where the update stands in the incident's timeline.

    Returns:
        The `PK` and `SK` pair.
    """
    posted = position.posted_at.isoformat(timespec="microseconds")
    return {"PK": updates_pk(org_id, incident_id), "SK": f"{UPDATE_PREFIX}{posted}#{position.update_id}"}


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


def ended_pk(org_id: str) -> str:
    """Return the partition key holding an org's resolved incidents by when they were resolved.

    Args:
        org_id: The org that owns the incidents.

    Returns:
        The partition key.
    """
    return f"{org_pk(org_id)}#{LIST_SEGMENT}{ENDED_LIST}"


def ended_entry_key(org_id: str, resolved_at: datetime, incident_id: str) -> dict[str, str]:
    """Return the primary key of a resolved incident's entry, ordered by when it was resolved.

    Args:
        org_id: The org that owns the incident.
        resolved_at: When the incident was resolved.
        incident_id: The incident, which breaks ties between equal times.

    Returns:
        The `PK` and `SK` pair.
    """
    resolved = resolved_at.astimezone(UTC).isoformat(timespec="microseconds")
    return {"PK": ended_pk(org_id), "SK": f"{resolved}#{incident_id}"}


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
    item.update(update_key(update.org_id, update.incident_id, UpdatePosition.of(update)))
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


class _ListSource(NamedTuple):
    """One stored list the incident list reads from, newest first.

    Attributes:
        condition: The key condition holding the list.
        filter_expression: What an item must also match, or None when every item does.
        org_id: The org whose list it is.
        state: The list the entries are in, or None when the incidents' own keys are read.
        monitor_id: The monitor whose incidents are read, or None for every incident.
    """

    condition: ConditionBase
    filter_expression: ConditionBase | None
    org_id: str
    state: IncidentState | None
    monitor_id: str | None

    def start_key(self, after: IncidentPosition | None) -> dict[str, Any] | None:
        """Return the key to read after for a position in the list.

        Args:
            after: The position the previous page ended at, or None for the first page.

        Returns:
            The key, which need not name a stored item, or None for the first page.

        Raises:
            InvalidStartKey: When the position names another monitor's incident.
        """
        if after is None:
            return None
        if self.state is not None:
            return dict(list_entry_key(self.org_id, self.state, after.started_at, after.incident_id))
        if not after.incident_id.startswith(f"{self.monitor_id}-"):
            raise InvalidStartKey
        return dict(incident_key(self.org_id, after.incident_id))


def _list_sources(org_id: str, wanted: IncidentFilter) -> list[_ListSource]:
    """Return the stored lists that together hold what a filter matches.

    A monitor's incidents are read from their own keys, which end in the start time, so their
    key order is the order they started in. Its open ones come from the org's open list
    instead, which stays short however long the monitor's history is.

    The open list always comes before the resolved one, so an incident resolved between the
    two reads is seen twice rather than missed.

    Args:
        org_id: The org.
        wanted: Which incidents to read.

    Returns:
        The lists.
    """
    monitor_id = wanted.monitor_id
    of_monitor = Attr("monitor_id").eq(monitor_id) if monitor_id is not None else None
    if of_monitor is None or wanted.state == "open":
        states: tuple[IncidentState, ...] = ("open", "resolved") if wanted.state is None else (wanted.state,)
        return [
            _ListSource(Key("PK").eq(list_pk(org_id, state)), of_monitor, org_id, state, monitor_id) for state in states
        ]
    own_keys = Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(f"{INCIDENT_PREFIX}{monitor_id}-")
    matching = of_monitor if wanted.state is None else of_monitor & Attr("resolved_at").exists()
    return [_ListSource(own_keys, matching, org_id, None, monitor_id)]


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

    def current(self, org_id: str, *, resolved_since: datetime) -> list[Incident]:
        """Read the org's open incidents and the ones resolved since a time.

        Reads only those once the org's older incidents have their entries. Until then it
        reads the whole history, since an incident without an entry would be missed. It never
        fills the entries in, so a caller needs no more than read access to the table.

        The open list is read before the ended one, so an incident resolved between the two
        reads is seen twice rather than missed, and only its resolved version is kept.

        Args:
            org_id: The org.
            resolved_since: The earliest resolution to include.

        Returns:
            The incidents, in no set order.
        """
        if not self._entries_filled(org_id):
            return [
                incident
                for incident in self._all_incidents(org_id)
                if incident.resolved_at is None or incident.resolved_at >= resolved_since
            ]
        since = resolved_since.astimezone(UTC).isoformat(timespec="microseconds")
        sources = [
            [_incident_from_item(item) for item in self.iter_all(pages, reason="completeness-check")]
            for pages in (
                self.query_pages(Key("PK").eq(list_pk(org_id, "open")), page_size=None, consistent=True),
                self.query_pages(
                    Key("PK").eq(ended_pk(org_id)) & Key("SK").gte(since), page_size=None, consistent=True
                ),
            )
        ]
        return newest_first(sources, limit=sum(map(len, sources))).incidents

    def _entries_filled(self, org_id: str) -> bool:
        """Say whether every incident of the org has its list entries.

        Args:
            org_id: The org.

        Returns:
            Whether the org's marker is stored.
        """
        return self.get({"PK": org_pk(org_id), "SK": LIST_FILLED_KEY}, consistent=True) is not None

    def _all_incidents(self, org_id: str) -> Iterator[Incident]:
        """Read every incident of the org from their own keys.

        Args:
            org_id: The org.

        Yields:
            Each incident.
        """
        pages = self.query_pages(
            Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(INCIDENT_PREFIX), page_size=None, consistent=True
        )
        for item in self.iter_all(pages, reason="completeness-check"):
            yield _incident_from_item(item)

    def listed(
        self, org_id: str, wanted: IncidentFilter, *, limit: int, after: IncidentPosition | None
    ) -> IncidentSlice:
        """Read one page of the org's incidents, the latest to start first.

        Args:
            org_id: The org.
            wanted: Which incidents to list.
            limit: The most incidents to return.
            after: The position the previous page ended at, or None for the first page.

        Returns:
            The page and where to resume.

        Raises:
            InvalidStartKey: When `after` is not a position in this list.
        """
        self.fill_list_entries(org_id)
        sources = [
            self._next_incidents(source, source.start_key(after), count=limit + 1)
            for source in _list_sources(org_id, wanted)
        ]
        return newest_first(sources, limit=limit)

    def listed_total(self, org_id: str, wanted: IncidentFilter) -> ListTotal:
        """Count the incidents a list holds, within the shared page budget.

        Args:
            org_id: The org.
            wanted: Which incidents to count.

        Returns:
            The count, exact when every page was read and a lower bound otherwise.
        """
        totals = [
            count_within_budget(
                self.count_pages(source.condition, filter_expression=source.filter_expression, consistent=True)
            )
            for source in _list_sources(org_id, wanted)
        ]
        return ListTotal(
            count=sum(total.count for total in totals), is_lower_bound=any(total.is_lower_bound for total in totals)
        )

    def _next_incidents(self, source: _ListSource, start_key: dict[str, Any] | None, *, count: int) -> list[Incident]:
        """Read on in one list until enough incidents pass its filter.

        Args:
            source: The list.
            start_key: The key to read after, or None to start at the newest.
            count: How many incidents to stop at.

        Returns:
            Up to `count` incidents, fewer only when the list ends first.
        """
        incidents: list[Incident] = []
        while True:
            page = self.query(
                source.condition,
                filter_expression=source.filter_expression,
                limit=count,
                start_key=start_key,
                ascending=False,
                consistent=True,
            )
            incidents.extend(_incident_from_item(item) for item in page.items)
            start_key = page.last_evaluated_key
            if start_key is None or len(incidents) >= count:
                return incidents[:count]

    def fill_list_entries(self, org_id: str) -> None:
        """Store the list entries of incidents written before entries were, once per org.

        Every writer keeps an incident's entry current, so this only has to reach the ones
        nobody has written since. Each entry is written only while its incident is still at
        the version read: a writer that got there first stored a newer entry itself. A marker
        records that the org is done, so later calls cost one read, and a call that fails part
        way leaves no marker and is simply run again.

        Args:
            org_id: The org.
        """
        if self._entries_filled(org_id):
            return
        for batch in batched(self._all_incidents(org_id), FILL_BATCH_SIZE, strict=False):
            self._fill_batch(batch)
        self.put({"PK": org_pk(org_id), "SK": LIST_FILLED_KEY})

    def _fill_batch(self, incidents: Sequence[Incident]) -> None:
        """Store the entries of the incidents that have not changed since they were read.

        Args:
            incidents: The incidents, few enough for one transaction.
        """
        actions = [action for incident in incidents for action in self._fill_actions(incident)]
        try:
            retry_transaction(partial(self.commit, actions))
        except IncidentConflictError:
            if len(incidents) > 1:
                for incident in incidents:
                    self._fill_batch([incident])

    def _fill_actions(self, incident: Incident) -> list[dict[str, Any]]:
        """Build the writes of one incident's entry, if the incident is still at the version read.

        Args:
            incident: The incident as it was read.

        Returns:
            The transaction actions.
        """
        unchanged = self.condition_check(
            incident_key(incident.org_id, incident.incident_id), condition=Attr("version").eq(incident.version)
        )
        return [unchanged, *self.list_entry_actions(incident)]

    def updates_page(
        self, org_id: str, incident_id: str, *, limit: int, after: UpdatePosition | None
    ) -> tuple[list[IncidentUpdate], UpdatePosition | None]:
        """Read one page of an incident's updates, newest first.

        Args:
            org_id: The org.
            incident_id: The incident.
            limit: The most updates to return.
            after: The position the previous page ended at, or None for the first page.

        Returns:
            The updates and the position to resume after, None when there are no more.
        """
        page = self.query(
            Key("PK").eq(updates_pk(org_id, incident_id)) & Key("SK").begins_with(UPDATE_PREFIX),
            limit=limit,
            start_key=update_key(org_id, incident_id, after) if after is not None else None,
            ascending=False,
        )
        updates = [_update_from_item(item) for item in page.items]
        return updates, UpdatePosition.of(updates[-1]) if updates and page.last_evaluated_key is not None else None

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
        """Build the writes that put an incident in the lists its state belongs to.

        Args:
            incident: The incident as it is about to be stored.

        Returns:
            The transaction actions: the entry's write and, for a resolved incident, the
            write of its entry by resolution time and the removal of its open entry.
        """
        org_id, incident_id, item = incident.org_id, incident.incident_id, _incident_item(incident)
        open_key = list_entry_key(org_id, "open", incident.started_at, incident_id)
        if incident.resolved_at is None:
            return [self.put_action({**item, **open_key})]
        return [
            self.put_action({**item, **list_entry_key(org_id, "resolved", incident.started_at, incident_id)}),
            self.put_action({**item, **ended_entry_key(org_id, incident.resolved_at, incident_id)}),
            self.delete_action(open_key),
        ]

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
