"""The incidents router: tenant-scoped incidents and their human updates at `/v1/incidents`.

The org every route acts in is the one the verified credential is bound to, never one the
client names, so an incident id from another org reads as not found.
"""

from datetime import UTC, datetime
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, HTTPException, Query, status
from webbpulse.dynamodb import InvalidStartKey, decode_start_key, encode_start_key, new_ulid
from webbpulse.http import CursorPage

from app.domains.incidents.lifecycle import IncidentResolvedError, declare, post_update
from app.domains.incidents.records import Incident, IncidentCreate, IncidentUpdate, IncidentUpdateCreate
from app.domains.incidents.repository import IncidentConflictError, IncidentRepository, incident_repository
from app.domains.monitors.router import current_org
from app.settings import get_settings

DEFAULT_PAGE_SIZE: Final = 50
MAX_PAGE_SIZE: Final = 100
NOT_FOUND: Final = "NOT_FOUND"
VERSION_CONFLICT: Final = "VERSION_CONFLICT"
INCIDENT_RESOLVED: Final = "INCIDENT_RESOLVED"
INVALID_CURSOR: Final = "INVALID_CURSOR"


class IncidentPage(CursorPage[Incident]):
    """One page of incidents and the cursor for the next."""


class IncidentUpdatePage(CursorPage[IncidentUpdate]):
    """One page of an incident's updates, newest first, and the cursor for the next."""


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


OrgId = Annotated[str, Depends(current_org)]
Repo = Annotated[IncidentRepository, Depends(get_repository)]
Now = Annotated[datetime, Depends(get_clock)]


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
def declare_incident(body: IncidentCreate, org_id: OrgId, repository: Repo, now: Now) -> PostedUpdate:
    """Declare a manual incident in the caller's org with its first update.

    Args:
        body: The incident and its first update.
        org_id: The caller's org.
        repository: The incident repository.
        now: The current time.

    Returns:
        The first update, with the new incident.
    """
    declared = declare(org_id, body, incident_id=new_ulid(now), update_id=new_ulid(now), now=now)
    repository.create(declared.incident, declared.update)
    return PostedUpdate(**declared.update.model_dump(), incident=declared.incident)


@router.get("")
def list_incidents(
    org_id: OrgId,
    repository: Repo,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=4096)] = None,
) -> IncidentPage:
    """List the caller's incidents one page at a time.

    Args:
        org_id: The caller's org.
        repository: The incident repository.
        limit: The page size.
        cursor: The `next_cursor` of the previous page, or None for the first.

    Returns:
        One page of incidents and the next cursor.
    """
    incidents, last_key = repository.list_page(org_id, limit=limit, start_key=_start_key(cursor, org_id))
    return IncidentPage(items=incidents, next_cursor=encode_start_key(last_key, scope=org_id))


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
def post_incident_update(
    incident_id: str, body: IncidentUpdateCreate, org_id: OrgId, repository: Repo, now: Now
) -> PostedUpdate:
    """Post a human update on one of the caller's incidents.

    Args:
        incident_id: The incident.
        body: The update and the incident version it was written against.
        org_id: The caller's org.
        repository: The incident repository.
        now: The current time.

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
    try:
        repository.post(posted.incident, posted.update, expected_version=current.version)
    except IncidentConflictError as error:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The incident changed since it was read.") from error
    return PostedUpdate(**posted.update.model_dump(), incident=posted.incident)


@router.get("/{incident_id}/updates")
def list_incident_updates(
    incident_id: str,
    org_id: OrgId,
    repository: Repo,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=4096)] = None,
) -> IncidentUpdatePage:
    """List one of the caller's incidents' updates, newest first.

    Args:
        incident_id: The incident.
        org_id: The caller's org.
        repository: The incident repository.
        limit: The page size.
        cursor: The `next_cursor` of the previous page, or None for the first.

    Returns:
        One page of updates and the next cursor.
    """
    _found(repository, org_id, incident_id)
    scope = f"{org_id}:{incident_id}"
    updates, last_key = repository.updates_page(org_id, incident_id, limit=limit, start_key=_start_key(cursor, scope))
    return IncidentUpdatePage(items=updates, next_cursor=encode_start_key(last_key, scope=scope))
