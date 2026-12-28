"""The incidents router: tenant-scoped incidents and their human updates at `/v1/incidents`.

The org every route acts in is the one the verified credential is bound to, never one the
client names, so an incident id from another org reads as not found.

Resolving a monitor-detected incident by hand also releases the monitor's open incident in
the same transaction, so the engine does not resolve it a second time and the monitor can
open a new one if it fails again.

Every stored declaration and update is published to the product bus as `incident.opened`,
`incident.updated` or `incident.resolved`, so the status pages showing the incident re-render.
"""

from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, HTTPException, Query, status
from webbpulse.dynamodb import InvalidStartKey, decode_start_key, encode_start_key, new_ulid
from webbpulse.listing import PagedResponse, include_total_query
from webbpulse.pagination import PageResult

from app.domains.alerts.dispatcher import alert_dispatcher
from app.domains.incidents.dispatch import IncidentDispatch, IncidentDispatcher
from app.domains.incidents.engine import release_open_incident
from app.domains.incidents.events import IncidentEvents, incident_events
from app.domains.incidents.lifecycle import IncidentResolvedError, declare, post_update
from app.domains.incidents.listing import IncidentFilter, IncidentPosition, IncidentState, UpdatePosition
from app.domains.incidents.records import Incident, IncidentCreate, IncidentUpdate, IncidentUpdateCreate
from app.domains.incidents.repository import (
    IncidentConflictError,
    IncidentRepository,
    StoredMonitorState,
    incident_repository,
)
from app.settings import get_settings
from app.tenancy import current_org

DEFAULT_PAGE_SIZE: Final = 50
MAX_PAGE_SIZE: Final = 100
NOT_FOUND: Final = "NOT_FOUND"
VERSION_CONFLICT: Final = "VERSION_CONFLICT"
INCIDENT_RESOLVED: Final = "INCIDENT_RESOLVED"
INVALID_CURSOR: Final = "INVALID_CURSOR"


class IncidentPage(PagedResponse[Incident]):
    """One page of incidents, newest first, the cursor for the next and, on the first page, the total."""


class IncidentUpdatePage(PagedResponse[IncidentUpdate]):
    """One page of an incident's updates, newest first, the next cursor and, on the first page, the total."""


class PostedUpdate(IncidentUpdate):
    """A posted update, with the incident's state after it.

    Attributes:
        incident: The incident after the update was applied.
    """

    incident: Incident


router = APIRouter(prefix="/v1/incidents", tags=["incidents"])


def _error(status_code: int, error_code: str, message: str) -> HTTPException:
    """Build a refusal in the shared envelope's `message` and `error_code` shape.

    Args:
        status_code: The HTTP status.
        error_code: The machine-readable code.
        message: The human-readable message.

    Returns:
        The exception to raise.
    """
    return HTTPException(status_code=status_code, detail={"message": message, "error_code": error_code})


def get_repository() -> IncidentRepository:
    """Return the incident repository for the process settings.

    Returns:
        The repository.
    """
    return incident_repository(get_settings())


def get_clock() -> datetime:
    """Return the current time, the seam tests pin.

    Returns:
        The current UTC time.
    """
    return datetime.now(UTC)


def get_dispatcher() -> IncidentDispatcher:
    """Return the dispatcher manual openings and resolutions go to.

    Returns:
        The queue dispatcher where sink queues are configured, the no-op one otherwise.
    """
    return alert_dispatcher(get_settings())


def get_events() -> IncidentEvents:
    """Return the publisher incident changes go to on the product bus.

    Returns:
        The bus publisher where a bus is named, one that drops events otherwise.
    """
    return incident_events(get_settings())


OrgId = Annotated[str, Depends(current_org)]
IncludeTotal = Annotated[bool, Depends(include_total_query)]
Repo = Annotated[IncidentRepository, Depends(get_repository)]
Now = Annotated[datetime, Depends(get_clock)]
Dispatcher = Annotated[IncidentDispatcher, Depends(get_dispatcher)]
Events = Annotated[IncidentEvents, Depends(get_events)]


def _found(repository: IncidentRepository, org_id: str, incident_id: str) -> Incident:
    """Read one of the org's incidents or refuse with 404.

    Args:
        repository: The incident repository.
        org_id: The org.
        incident_id: The incident.

    Returns:
        The incident.

    Raises:
        HTTPException: 404 when the org holds no incident by that id.
    """
    incident = repository.find(org_id, incident_id)
    if incident is None:
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Incident not found.")
    return incident


def _released_monitor(repository: IncidentRepository, incident: Incident) -> StoredMonitorState | None:
    """Read the monitor state a manual resolve must release, if any.

    Args:
        repository: The incident repository.
        incident: The incident being resolved.

    Returns:
        The monitor's released state at the version it was read, or None when the incident
        is manual or its monitor no longer holds it open.
    """
    if incident.monitor_id is None:
        return None
    stored = repository.monitor_state(incident.org_id, incident.monitor_id)
    released = release_open_incident(stored.state, incident.incident_id)
    return StoredMonitorState(state=released, version=stored.version) if released is not None else None


def _start_key(cursor: str | None, scope: str) -> dict[str, Any] | None:
    """Decode a page cursor issued for one scope.

    Args:
        cursor: The `next_cursor` of the previous page, or None for the first.
        scope: What the cursor must have been issued for.

    Returns:
        The key to resume after, or None for the first page.

    Raises:
        HTTPException: 400 when the cursor is malformed or was issued for another scope.
    """
    try:
        return decode_start_key(cursor, scope=scope)
    except InvalidStartKey as error:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_CURSOR, str(error)) from error


@router.post("", status_code=status.HTTP_201_CREATED)
def declare_incident(  # noqa: PLR0913
    body: IncidentCreate,
    *,
    org_id: OrgId,
    repository: Repo,
    now: Now,
    dispatcher: Dispatcher,
    events: Events,
) -> PostedUpdate:
    """Declare a manual incident in the caller's org with its first update.

    Args:
        body: The incident and its first update.
        org_id: The caller's org.
        repository: The incident repository.
        now: The current time.
        dispatcher: Where the opening goes once stored.
        events: Where the opening is published once stored.

    Returns:
        The first update, with the new incident.
    """
    declared = declare(org_id, body, incident_id=new_ulid(now), update_id=new_ulid(now), now=now)
    repository.create(declared.incident, declared.update)
    events.publish("incident.opened", declared.incident)
    dispatcher.dispatch(IncidentDispatch(org_id=org_id, monitor_id=None, effect=declared.effect))
    return PostedUpdate(**declared.update.model_dump(), incident=declared.incident)


@router.get("")
def list_incidents(  # noqa: PLR0913
    *,
    org_id: OrgId,
    repository: Repo,
    include_total: IncludeTotal,
    state: Annotated[IncidentState | None, Query()] = None,
    monitor_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=4096)] = None,
) -> IncidentPage:
    """List the caller's incidents one page at a time, the latest to start first.

    Args:
        org_id: The caller's org.
        repository: The incident repository.
        include_total: Whether to answer the list's total on the first page, `?include_total`.
        state: `open` or `resolved` incidents only, or None for both.
        monitor_id: The monitor the incidents belong to, or None for every incident.
        limit: The page size.
        cursor: The `next_cursor` of the previous page, issued for the same filters, or None
            for the first.

    Returns:
        One page of incidents, the next cursor and, on the first page, the list's total,
        which is a lower bound once a list is too long to count within the page budget.

    Raises:
        HTTPException: 400 when the cursor is malformed or was issued for another list.
    """
    wanted = IncidentFilter(state=state, monitor_id=monitor_id)
    scope = wanted.scope(org_id)
    start_key = _start_key(cursor, scope)
    try:
        after = IncidentPosition.from_key(start_key) if start_key is not None else None
        listed = repository.listed(org_id, wanted, limit=limit, after=after)
    except InvalidStartKey as error:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_CURSOR, str(error)) from error
    page = PageResult(
        items=listed.incidents,
        next_cursor=encode_start_key(listed.last.to_key() if listed.last is not None else None, scope=scope),
    )
    return IncidentPage.from_result(
        page,
        request_cursor=cursor,
        total=partial(repository.listed_total, org_id, wanted),
        include_total=include_total,
    )


@router.get("/{incident_id}")
def get_incident(incident_id: str, org_id: OrgId, repository: Repo) -> Incident:
    """Read one of the caller's incidents.

    Args:
        incident_id: The incident.
        org_id: The caller's org.
        repository: The incident repository.

    Returns:
        The incident.
    """
    return _found(repository, org_id, incident_id)


@router.post("/{incident_id}/updates", status_code=status.HTTP_201_CREATED)
def post_incident_update(  # noqa: PLR0913
    incident_id: str,
    body: IncidentUpdateCreate,
    *,
    org_id: OrgId,
    repository: Repo,
    now: Now,
    dispatcher: Dispatcher,
    events: Events,
) -> PostedUpdate:
    """Post a human update on one of the caller's incidents.

    Args:
        incident_id: The incident.
        body: The update and the incident version it was written against.
        org_id: The caller's org.
        repository: The incident repository.
        now: The current time.
        dispatcher: Where a resolution goes once stored.
        events: Where the update or resolution is published once stored.

    Returns:
        The update, with the incident's state after it.

    Raises:
        HTTPException: 404 when absent, 409 on a stale version or a resolved incident.
    """
    current = _found(repository, org_id, incident_id)
    if body.version != current.version:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The incident changed since it was read.")
    try:
        posted = post_update(current, body, update_id=new_ulid(now), now=now)
    except IncidentResolvedError as error:
        raise _error(status.HTTP_409_CONFLICT, INCIDENT_RESOLVED, "The incident is resolved.") from error
    released = _released_monitor(repository, current) if posted.effect is not None else None
    try:
        repository.post(posted.incident, posted.update, expected_version=current.version, monitor_state=released)
    except IncidentConflictError as error:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The incident changed since it was read.") from error
    events.publish("incident.updated" if posted.effect is None else "incident.resolved", posted.incident)
    if posted.effect is not None:
        dispatcher.dispatch(IncidentDispatch(org_id=org_id, monitor_id=current.monitor_id, effect=posted.effect))
    return PostedUpdate(**posted.update.model_dump(), incident=posted.incident)


@router.get("/{incident_id}/updates")
def list_incident_updates(  # noqa: PLR0913
    incident_id: str,
    *,
    org_id: OrgId,
    repository: Repo,
    include_total: IncludeTotal,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=4096)] = None,
) -> IncidentUpdatePage:
    """List one of the caller's incidents' updates, newest first.

    Args:
        incident_id: The incident.
        org_id: The caller's org.
        repository: The incident repository.
        include_total: Whether to count the list on the first page, `?include_total`.
        limit: The page size.
        cursor: The `next_cursor` of the previous page, or None for the first.

    Returns:
        One page of updates, the next cursor and, on the first page, the list's total.

    Raises:
        HTTPException: 404 when absent, 400 when the cursor is malformed or was issued for
            another incident.
    """
    _found(repository, org_id, incident_id)
    scope = f"{org_id}:{incident_id}"
    start_key = _start_key(cursor, scope)
    try:
        after = UpdatePosition.from_key(start_key) if start_key is not None else None
    except InvalidStartKey as error:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_CURSOR, str(error)) from error
    updates, last = repository.updates_page(org_id, incident_id, limit=limit, after=after)
    page = PageResult(
        items=updates, next_cursor=encode_start_key(last.to_key() if last is not None else None, scope=scope)
    )
    return IncidentUpdatePage.from_result(
        page,
        request_cursor=cursor,
        total=partial(repository.updates_total, org_id, incident_id),
        include_total=include_total,
    )
