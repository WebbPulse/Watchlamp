"""The maintenance router: tenant-scoped scheduled windows at `/v1/maintenance`.

The org every route acts in is the one the verified credential is bound to, never one the
client names, so a window id from another org reads as not found.
"""

from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from webbpulse.dynamodb import InvalidStartKey, decode_start_key, encode_start_key, new_ulid
from webbpulse.listing import PagedResponse, include_total_query
from webbpulse.pagination import PageResult

from app.domains.incidents.sanitize import sanitize_markdown
from app.domains.maintenance.models import (
    MaintenanceCreate,
    MaintenanceUpdate,
    MaintenanceWindow,
    check_interval,
)
from app.domains.maintenance.repository import (
    MaintenanceConflictError,
    MaintenanceRepository,
    maintenance_repository,
)
from app.settings import get_settings
from app.tenancy import current_org

DEFAULT_PAGE_SIZE: Final = 50
MAX_PAGE_SIZE: Final = 100
NOT_FOUND: Final = "NOT_FOUND"
VERSION_CONFLICT: Final = "VERSION_CONFLICT"
INVALID_CURSOR: Final = "INVALID_CURSOR"
INVALID_WINDOW: Final = "INVALID_WINDOW"


class MaintenancePage(PagedResponse[MaintenanceWindow]):
    """One page of maintenance windows, the cursor for the next and, on the first page, the total."""


router = APIRouter(prefix="/v1/maintenance", tags=["maintenance"])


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


def get_repository() -> MaintenanceRepository:
    """Return the maintenance repository for the process settings.

    Returns:
        The repository.
    """
    return maintenance_repository(get_settings())


def get_clock() -> datetime:
    """Return the current time, the seam tests pin.

    Returns:
        The current UTC time.
    """
    return datetime.now(UTC)


OrgId = Annotated[str, Depends(current_org)]
IncludeTotal = Annotated[bool, Depends(include_total_query)]
Repo = Annotated[MaintenanceRepository, Depends(get_repository)]
Now = Annotated[datetime, Depends(get_clock)]


def _found(repository: MaintenanceRepository, org_id: str, maintenance_id: str) -> MaintenanceWindow:
    """Read one of the org's windows or refuse with 404.

    Args:
        repository: The maintenance repository.
        org_id: The org.
        maintenance_id: The window.

    Returns:
        The window.

    Raises:
        HTTPException: 404 when the org holds no window by that id.
    """
    window = repository.find(org_id, maintenance_id)
    if window is None:
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Maintenance window not found.")
    return window


def _version_conflict() -> HTTPException:
    """Build the 409 for a change based on a stale version.

    Returns:
        The exception to raise.
    """
    return _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The maintenance window changed since it was read.")


@router.post("", status_code=status.HTTP_201_CREATED)
def schedule_maintenance(body: MaintenanceCreate, org_id: OrgId, repository: Repo, now: Now) -> MaintenanceWindow:
    """Schedule a maintenance window in the caller's org.

    Args:
        body: The window.
        org_id: The caller's org.
        repository: The maintenance repository.
        now: The current time.

    Returns:
        The scheduled window.
    """
    window = MaintenanceWindow(
        maintenance_id=new_ulid(now),
        org_id=org_id,
        title=body.title,
        description=sanitize_markdown(body.description),
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        components=tuple(body.components),
        version=1,
        created_at=now,
        updated_at=now,
    )
    repository.create(window)
    return window


@router.get("")
def list_maintenance(
    org_id: OrgId,
    repository: Repo,
    include_total: IncludeTotal,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=4096)] = None,
) -> MaintenancePage:
    """List the caller's maintenance windows one page at a time, newest first.

    Args:
        org_id: The caller's org.
        repository: The maintenance repository.
        include_total: Whether to count the list on the first page, `?include_total`.
        limit: The page size.
        cursor: The `next_cursor` of the previous page, or None for the first.

    Returns:
        One page of windows, the next cursor and, on the first page, the list's total.

    Raises:
        HTTPException: 400 when the cursor is malformed or was issued to another org.
    """
    try:
        start_key: dict[str, Any] | None = decode_start_key(cursor, scope=org_id)
    except InvalidStartKey as error:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_CURSOR, str(error)) from error
    windows, last_key = repository.list_page(org_id, limit=limit, start_key=start_key)
    page = PageResult(items=windows, next_cursor=encode_start_key(last_key, scope=org_id))
    return MaintenancePage.from_result(
        page, request_cursor=cursor, total=partial(repository.total, org_id), include_total=include_total
    )


@router.get("/{maintenance_id}")
def get_maintenance(maintenance_id: str, org_id: OrgId, repository: Repo) -> MaintenanceWindow:
    """Read one of the caller's maintenance windows.

    Args:
        maintenance_id: The window.
        org_id: The caller's org.
        repository: The maintenance repository.

    Returns:
        The window.
    """
    return _found(repository, org_id, maintenance_id)


@router.patch("/{maintenance_id}")
def update_maintenance(
    maintenance_id: str, body: MaintenanceUpdate, org_id: OrgId, repository: Repo, now: Now
) -> MaintenanceWindow:
    """Change a window, provided it is still at the version the caller read.

    Args:
        maintenance_id: The window.
        body: The fields to change and the version they were based on.
        org_id: The caller's org.
        repository: The maintenance repository.
        now: The current time.

    Returns:
        The updated window.

    Raises:
        HTTPException: 404 when absent, 409 on a stale version, 422 when the new times
            leave the window empty or too long.
    """
    current = _found(repository, org_id, maintenance_id)
    if body.version != current.version:
        raise _version_conflict()
    changes: dict[str, object] = body.model_dump(exclude={"version"}, exclude_none=True)
    if body.description is not None:
        changes["description"] = sanitize_markdown(body.description)
    if body.components is not None:
        changes["components"] = tuple(body.components)
    starts_at = body.starts_at or current.starts_at
    ends_at = body.ends_at or current.ends_at
    try:
        check_interval(starts_at, ends_at)
    except ValueError as error:
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, INVALID_WINDOW, str(error)) from error
    changes["version"] = current.version + 1
    changes["updated_at"] = now
    updated = current.model_copy(update=changes)
    try:
        repository.replace(updated, expected_version=current.version)
    except MaintenanceConflictError as error:
        raise _version_conflict() from error
    return updated


@router.delete("/{maintenance_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_maintenance(maintenance_id: str, org_id: OrgId, repository: Repo) -> Response:
    """Cancel one of the caller's maintenance windows.

    Args:
        maintenance_id: The window.
        org_id: The caller's org.
        repository: The maintenance repository.

    Returns:
        An empty 204.

    Raises:
        HTTPException: 404 when the org holds no window by that id.
    """
    if not repository.remove(org_id, maintenance_id):
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Maintenance window not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
