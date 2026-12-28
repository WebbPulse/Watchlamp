"""The paged incident list, read from the mocked table through the repository."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from webbpulse.dynamodb import TRANSACT_WRITE_LIMIT, InvalidStartKey, Page, TransactionCanceled

from app.domains.incidents import repository as repository_module
from app.domains.incidents.listing import IncidentFilter, IncidentPosition, IncidentState, newest_first
from app.domains.incidents.models import deterministic_incident_id
from app.domains.incidents.records import Incident, IncidentUpdate
from app.domains.incidents.repository import IncidentRepository, incident_key, org_pk
from app.settings import get_settings

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from mypy_boto3_dynamodb.service_resource import Table

ORG = "org-1"
OTHER_ORG = "org-2"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
EVERYTHING = IncidentFilter()


class ObservedRepository(IncidentRepository):
    """A repository that counts what its queries read and can interrupt a transaction.

    Attributes:
        items_read: How many items every query so far has read, before any filter.
        largest_transaction: The most actions any transaction so far has held.
        before_transaction: Runs once, just before the next transaction is sent.
    """

    items_read: int = 0
    largest_transaction: int = 0
    before_transaction: Callable[[], None] | None = None

    def query(self, *args: Any, **kwargs: Any) -> Page:
        """Run a query and count the items it read.

        Args:
            args: As the shared repository takes them.
            kwargs: As the shared repository takes them.

        Returns:
            The page.
        """
        page = super().query(*args, **kwargs)
        self.items_read += page.scanned_count
        return page

    def transact_write(self, actions: Sequence[Mapping[str, Any]], *, client_request_token: str | None = None) -> None:
        """Note the transaction's size and run the pending interruption, then the transaction.

        Args:
            actions: The transaction's actions.
            client_request_token: The idempotency token, or None.
        """
        self.largest_transaction = max(self.largest_transaction, len(actions))
        interruption, self.before_transaction = self.before_transaction, None
        if interruption is not None:
            interruption()
        super().transact_write(actions, client_request_token=client_request_token)


@pytest.fixture
def repository(table: Table) -> ObservedRepository:
    """Return an observed incident repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    settings = get_settings()
    return ObservedRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def _incident(
    minute: int, *, monitor_id: str | None = "mon1", state: IncidentState = "resolved", org_id: str = ORG
) -> Incident:
    """Build an incident that started some minutes after T0.

    Args:
        minute: How many minutes after T0 it started.
        monitor_id: The monitor it belongs to, or None for a manual one.
        state: Whether it is open or resolved.
        org_id: The org that owns it.

    Returns:
        The incident.
    """
    started = T0 + timedelta(minutes=minute)
    incident_id = f"01M{minute:05}" if monitor_id is None else deterministic_incident_id(org_id, monitor_id, started)
    return Incident(
        incident_id=incident_id,
        org_id=org_id,
        source="manual" if monitor_id is None else "monitor",
        monitor_id=monitor_id,
        dedup_key=f"{org_id}:{monitor_id or 'manual'}:{incident_id}",
        title="Homepage is down",
        severity="critical",
        status="investigating" if state == "open" else "resolved",
        components=(),
        started_at=started,
        resolved_at=None if state == "open" else started + timedelta(seconds=30),
        version=1,
        created_at=started,
        updated_at=started,
    )


def _update(incident: Incident) -> IncidentUpdate:
    """Build an update carrying an incident's current status.

    Args:
        incident: The incident.

    Returns:
        The update.
    """
    return IncidentUpdate(
        update_id=f"{incident.incident_id}-{incident.version}",
        incident_id=incident.incident_id,
        org_id=incident.org_id,
        status=incident.status,
        body="Update.",
        posted_at=incident.updated_at,
    )


def _store(repository: IncidentRepository, *incidents: Incident) -> list[str]:
    """Store incidents as every writer does.

    Args:
        repository: The incident repository.
        incidents: The incidents.

    Returns:
        Their ids.
    """
    for incident in incidents:
        repository.create(incident, _update(incident))
    return [incident.incident_id for incident in incidents]


def _store_without_entry(repository: IncidentRepository, *incidents: Incident) -> list[str]:
    """Store incidents as they were before list entries existed.

    Args:
        repository: The incident repository.
        incidents: The incidents.

    Returns:
        Their ids.
    """
    for incident in incidents:
        key = incident_key(incident.org_id, incident.incident_id)
        repository.put({**incident.model_dump(mode="json", exclude_none=True), **key})
    return [incident.incident_id for incident in incidents]


def _resolved(incident: Incident) -> Incident:
    """Return an open incident as its resolving update leaves it.

    Args:
        incident: The open incident.

    Returns:
        The resolved incident.
    """
    return incident.model_copy(
        update={"status": "resolved", "resolved_at": incident.started_at, "version": incident.version + 1}
    )


def _walk(repository: IncidentRepository, wanted: IncidentFilter, *, limit: int) -> list[list[str]]:
    """Read a list page by page to its end.

    Args:
        repository: The incident repository.
        wanted: Which incidents to list.
        limit: The page size.

    Returns:
        Each page's incident ids.
    """
    pages: list[list[str]] = []
    after: IncidentPosition | None = None
    while True:
        page = repository.listed(ORG, wanted, limit=limit, after=after)
        pages.append([incident.incident_id for incident in page.incidents])
        after = page.last
        if after is None:
            return pages


@pytest.mark.parametrize(
    "wanted",
    [
        EVERYTHING,
        IncidentFilter(state="open"),
        IncidentFilter(state="resolved"),
        IncidentFilter(monitor_id="mon1"),
        IncidentFilter(state="open", monitor_id="mon1"),
        IncidentFilter(state="resolved", monitor_id="mon1"),
    ],
)
def test_a_page_reads_no_more_as_history_grows(repository: ObservedRepository, wanted: IncidentFilter) -> None:
    """A page over a long history reads at most its own size from each of the two lists."""
    _store(repository, _incident(100, state="open"), *(_incident(minute) for minute in range(60)))
    repository.fill_list_entries(ORG)
    repository.items_read = 0

    page = repository.listed(ORG, wanted, limit=5, after=None)

    assert page.incidents
    assert repository.items_read <= 2 * (5 + 1)


@pytest.mark.parametrize("limit", [1, 2, 3, 7])
def test_pages_join_into_the_whole_list(repository: ObservedRepository, limit: int) -> None:
    """Whatever the page size, open and resolved incidents interleave with none lost or repeated."""
    incidents = [
        _incident(
            minute, monitor_id=[None, "mon1", "mon1-b"][minute % 3], state="open" if minute % 4 == 0 else "resolved"
        )
        for minute in range(12)
    ]
    _store(repository, *incidents)
    newest = incidents[::-1]

    for wanted in (
        IncidentFilter(state=state, monitor_id=monitor_id)
        for state in (None, "open", "resolved")
        for monitor_id in (None, "mon1")
    ):
        expected = [
            incident.incident_id
            for incident in newest
            if wanted.monitor_id in (None, incident.monitor_id)
            and wanted.state in (None, "open" if incident.resolved_at is None else "resolved")
        ]
        pages = _walk(repository, wanted, limit=limit)
        total = repository.listed_total(ORG, wanted)

        assert [incident_id for page in pages for incident_id in page] == expected
        assert all(len(page) == limit for page in pages[:-1])
        assert (total.count, total.is_lower_bound) == (len(expected), False)


def test_a_position_outside_the_monitors_incidents_is_refused(repository: ObservedRepository) -> None:
    """A position naming another monitor's incident cannot start a monitor's list."""
    after = IncidentPosition(started_at=T0, incident_id="mon2-20261209T120000000000Z")

    with pytest.raises(InvalidStartKey):
        repository.listed(ORG, IncidentFilter(monitor_id="mon1"), limit=5, after=after)


def test_an_incident_seen_in_both_lists_is_returned_once() -> None:
    """One resolved between the two reads is listed once, resolved."""
    incident = _incident(0, state="open")

    page = newest_first([[incident], [_resolved(incident)]], limit=5)

    assert page.incidents == [_resolved(incident)]
    assert page.last is None


def test_older_incidents_are_filled_in_once(repository: ObservedRepository) -> None:
    """The first list stores the missing entries of its own org, and later ones only read."""
    older = _store_without_entry(repository, *(_incident(minute) for minute in range(30)))
    _store_without_entry(repository, _incident(0, org_id=OTHER_ORG))
    newer = _store(repository, _incident(40, monitor_id=None, state="open"))

    assert _walk(repository, EVERYTHING, limit=50) == [[*newer, *older[::-1]]]

    repository.items_read = 0
    repository.listed(ORG, IncidentFilter(state="open"), limit=5, after=None)
    assert repository.items_read == 1


def test_current_incidents_cost_no_more_as_history_grows(repository: ObservedRepository) -> None:
    """Only the open incidents and those resolved since the cutoff are read, however many came before."""
    cutoff = T0 + timedelta(minutes=200)
    long_running = _incident(0).model_copy(update={"resolved_at": cutoff})
    expected = _store(repository, _incident(201), _incident(1, state="open"), long_running)
    repository.fill_list_entries(ORG)

    def items_read() -> int:
        """Read the current incidents.

        Returns:
            How many items the read cost.
        """
        repository.items_read = 0
        current = repository.current(ORG, resolved_since=cutoff)
        assert {incident.incident_id for incident in current} == set(expected)
        return repository.items_read

    before = items_read()
    _store(repository, *(_incident(minute) for minute in range(2, 62)))

    assert before == items_read() == len(expected)


def test_current_incidents_include_those_without_entries_before_and_after_the_fill(
    repository: ObservedRepository,
) -> None:
    """An org marked done before the ended entries existed is read whole, then filled in once more."""
    cutoff = T0 + timedelta(minutes=5)
    long_running = _incident(1).model_copy(update={"resolved_at": cutoff})
    expected = _store_without_entry(repository, _incident(6), long_running, _incident(0, state="open"))
    _store_without_entry(repository, _incident(2), _incident(7, org_id=OTHER_ORG))
    repository.put({"PK": org_pk(ORG), "SK": "INCLIST"})

    before = repository.current(ORG, resolved_since=cutoff)
    repository.fill_list_entries(ORG)
    repository.items_read = 0
    after = repository.current(ORG, resolved_since=cutoff)

    assert {incident.incident_id for incident in before} == set(expected)
    assert {incident.incident_id for incident in after} == set(expected)
    assert repository.items_read == len(expected)


def test_a_full_batch_of_the_fill_fits_in_one_transaction(repository: ObservedRepository) -> None:
    """Resolved incidents take the most actions each, and a whole batch of them still fits."""
    _store_without_entry(repository, *(_incident(minute) for minute in range(repository_module.FILL_BATCH_SIZE)))
    repository.largest_transaction = 0

    repository.fill_list_entries(ORG)

    per_incident = repository_module.FILL_ACTIONS_PER_INCIDENT
    assert repository.largest_transaction == repository_module.FILL_BATCH_SIZE * per_incident
    assert repository.largest_transaction <= TRANSACT_WRITE_LIMIT


def test_a_later_page_fills_in_older_incidents_too(repository: ObservedRepository) -> None:
    """A list half read when entries were introduced goes on to its end."""
    older, newer = _incident(0), _incident(1)
    _store_without_entry(repository, older, newer)

    page = repository.listed(ORG, EVERYTHING, limit=5, after=IncidentPosition.of(newer))

    assert page.incidents == [older]


def test_an_incident_resolved_during_the_fill_keeps_its_newer_entry(repository: ObservedRepository) -> None:
    """The fill never puts back the open entry of an incident a writer just resolved."""
    changing, other = _incident(1, state="open"), _incident(0, state="open")
    _store_without_entry(repository, changing, other)
    resolved = _resolved(changing)
    repository.before_transaction = lambda: repository.post(resolved, _update(resolved), expected_version=1)

    repository.fill_list_entries(ORG)

    assert _walk(repository, IncidentFilter(state="open"), limit=5) == [[other.incident_id]]
    assert _walk(repository, IncidentFilter(state="resolved"), limit=5) == [[changing.incident_id]]


def test_a_fill_that_meets_contention_is_retried(repository: ObservedRepository) -> None:
    """Two first lists at once contend for the same entries, and the loser tries again."""
    [incident_id] = _store_without_entry(repository, _incident(0))

    def contend() -> None:
        """Cancel the transaction as DynamoDB does when another holds an item."""
        raise TransactionCanceled([{"Code": "TransactionConflict"}])

    repository.before_transaction = contend

    assert _walk(repository, EVERYTHING, limit=5) == [[incident_id]]


def test_a_fill_that_fails_is_run_again(repository: ObservedRepository, monkeypatch: pytest.MonkeyPatch) -> None:
    """An org is only marked done after every entry is stored."""
    monkeypatch.setattr(repository_module, "FILL_BATCH_SIZE", 1)
    ids = _store_without_entry(repository, _incident(0), _incident(1))

    def fail() -> None:
        """Fail the transaction for a reason a retry does not fix."""
        raise TransactionCanceled([{"Code": "ValidationError"}])

    repository.before_transaction = fail
    with pytest.raises(TransactionCanceled):
        repository.listed(ORG, EVERYTHING, limit=5, after=None)

    assert _walk(repository, EVERYTHING, limit=5) == [ids[::-1]]
