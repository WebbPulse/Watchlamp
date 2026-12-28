"""The status pages router: tenant-scoped CRUD at `/v1/status-pages`.

The org every route acts in is the one the verified credential is bound to, never one the
client names, so a page id from another org reads as not found. Attaching a custom domain
is refused on Free, and under the shared status domain on every plan; removing one is always
allowed. Each write is followed by the hostname routes the status host router reads, except a
custom domain's, which waits until a read of the page finds its DNS pointing at the page.
"""

import logging
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, Final, Protocol

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from webbpulse.dynamodb import InvalidStartKey, decode_start_key, encode_start_key, new_ulid
from webbpulse.listing import PagedResponse, include_total_query
from webbpulse.pagination import PageResult

from app.domains.monitors.plans import Plan, PlanLimitExceededError, check_custom_domain
from app.domains.monitors.repository import monitor_repository
from app.domains.statuspages.custom_domains import CustomDomains, custom_domains
from app.domains.statuspages.hosts import HostRouter, host_router
from app.domains.statuspages.models import StatusPage, StatusPageCreate, StatusPageDetail, StatusPageUpdate
from app.domains.statuspages.repository import (
    DomainTakenError,
    SlugTakenError,
    StatusPageConflictError,
    StatusPageRepository,
    status_page_repository,
)
from app.settings import get_settings
from app.tenancy import current_org

_log: Final = logging.getLogger(__name__)

DEFAULT_PAGE_SIZE: Final = 50
MAX_PAGE_SIZE: Final = 100
NOT_FOUND: Final = "NOT_FOUND"
VERSION_CONFLICT: Final = "VERSION_CONFLICT"
INVALID_CURSOR: Final = "INVALID_CURSOR"
PLAN_LIMIT: Final = "PLAN_LIMIT_EXCEEDED"
SLUG_TAKEN: Final = "SLUG_TAKEN"
DOMAIN_TAKEN: Final = "DOMAIN_TAKEN"
RESERVED_DOMAIN: Final = "RESERVED_DOMAIN"


class PlanReader(Protocol):
    """Reads the plan an org is on."""

    def plan(self, org_id: str) -> Plan:
        """Return the org's plan.

        Args:
            org_id: The org.

        Returns:
            The plan.
        """
        ...


class StatusPagePage(PagedResponse[StatusPage]):
    """One page of status pages, the cursor for the next and, on the first page, the total."""


router = APIRouter(prefix="/v1/status-pages", tags=["status-pages"])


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


def get_repository() -> StatusPageRepository:
    """Return the status page repository for the process settings.

    Returns:
        The repository.
    """
    return status_page_repository(get_settings())


def get_plans() -> PlanReader:
    """Return the reader of each org's plan, which the monitors domain records.

    Returns:
        The plan reader.
    """
    return monitor_repository(get_settings())


def get_host_router() -> HostRouter:
    """Return the router that keeps each page's hostname routes current.

    Returns:
        The host router.
    """
    return host_router(get_settings())


def get_custom_domains(hosts: Annotated[HostRouter, Depends(get_host_router)]) -> CustomDomains:
    """Return the reporter of each custom domain's state.

    Args:
        hosts: The host router.

    Returns:
        The reporter.
    """
    return custom_domains(get_settings(), hosts)


def get_clock() -> datetime:
    """Return the current time, the seam tests pin.

    Returns:
        The current UTC time.
    """
    return datetime.now(UTC)


OrgId = Annotated[str, Depends(current_org)]
IncludeTotal = Annotated[bool, Depends(include_total_query)]
Repo = Annotated[StatusPageRepository, Depends(get_repository)]
Plans = Annotated[PlanReader, Depends(get_plans)]
Hosts = Annotated[HostRouter, Depends(get_host_router)]
Domains = Annotated[CustomDomains, Depends(get_custom_domains)]
Now = Annotated[datetime, Depends(get_clock)]


def _found(repository: StatusPageRepository, org_id: str, page_id: str) -> StatusPage:
    """Read one of the org's pages or refuse with 404.

    Args:
        repository: The status page repository.
        org_id: The org.
        page_id: The page.

    Returns:
        The page.

    Raises:
        HTTPException: 404 when the org holds no page by that id.
    """
    page = repository.find(org_id, page_id)
    if page is None:
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Status page not found.")
    return page


def _gate(plans: PlanReader, hosts: HostRouter, org_id: str, custom_domain: str | None) -> None:
    """Refuse a custom domain the status domain reserves or the org's plan does not include.

    Args:
        plans: The plan reader.
        hosts: The host router, which knows the status domain.
        org_id: The caller's org.
        custom_domain: The hostname being attached, or None.

    Raises:
        HTTPException: 422 under the status domain, 403 when the plan does not include custom
            domains.
    """
    if custom_domain is None:
        return
    if hosts.reserves(custom_domain):
        raise _error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            RESERVED_DOMAIN,
            "A custom domain cannot sit under the shared status domain.",
        )
    try:
        check_custom_domain(plans.plan(org_id), custom_domain)
    except PlanLimitExceededError as error:
        raise _error(status.HTTP_403_FORBIDDEN, PLAN_LIMIT, str(error)) from error


def _log_domain_change(previous: StatusPage | None, current: StatusPage | None) -> None:
    """Log a custom domain attached or detached, which its certificate in Terraform must follow.

    Args:
        previous: The page before the write, or None when it was just created.
        current: The page after the write, or None when it was deleted.
    """
    before = previous.custom_domain if previous is not None else None
    after = current.custom_domain if current is not None else None
    if before == after:
        return
    if previous is not None and before is not None:
        _log.info(
            "status_page_custom_domain_detached",
            extra={"org_id": previous.org_id, "page_id": previous.page_id, "custom_domain": before},
        )
    if current is not None and after is not None:
        _log.info(
            "status_page_custom_domain_attached",
            extra={"org_id": current.org_id, "page_id": current.page_id, "custom_domain": after},
        )


def _write_refusal(error: Exception) -> HTTPException:
    """Turn a lost write into its 409.

    Args:
        error: What the repository raised.

    Returns:
        The exception to raise.
    """
    if isinstance(error, SlugTakenError):
        return _error(status.HTTP_409_CONFLICT, SLUG_TAKEN, "That slug is already in use.")
    if isinstance(error, DomainTakenError):
        return _error(status.HTTP_409_CONFLICT, DOMAIN_TAKEN, "That custom domain is already in use.")
    return _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The status page changed since it was read.")


@router.post("", status_code=status.HTTP_201_CREATED)
def create_status_page(  # noqa: PLR0913
    body: StatusPageCreate, *, org_id: OrgId, repository: Repo, plans: Plans, hosts: Hosts, now: Now
) -> StatusPage:
    """Create a status page in the caller's org and route its hostnames to it.

    Args:
        body: The page.
        org_id: The caller's org.
        repository: The status page repository.
        plans: The plan reader.
        hosts: The host router.
        now: The current time.

    Returns:
        The created page.

    Raises:
        HTTPException: 403 for a custom domain on Free, 422 for one under the status domain,
            409 when the slug or domain is taken.
    """
    _gate(plans, hosts, org_id, body.custom_domain)
    page = StatusPage(
        page_id=new_ulid(now),
        org_id=org_id,
        slug=body.slug,
        title=body.title,
        components=tuple(body.components),
        theme=body.theme,
        custom_domain=body.custom_domain,
        version=1,
        created_at=now,
        updated_at=now,
    )
    try:
        repository.create(page)
    except (StatusPageConflictError, SlugTakenError, DomainTakenError) as error:
        raise _write_refusal(error) from error
    hosts.sync(previous=None, current=page)
    _log_domain_change(None, page)
    return page


@router.get("")
def list_status_pages(
    org_id: OrgId,
    repository: Repo,
    include_total: IncludeTotal,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Query(max_length=4096)] = None,
) -> StatusPagePage:
    """List the caller's status pages one page at a time, oldest first.

    Args:
        org_id: The caller's org.
        repository: The status page repository.
        include_total: Whether to count the list on the first page, `?include_total`.
        limit: The page size.
        cursor: The `next_cursor` of the previous page, or None for the first.

    Returns:
        One page of status pages, the next cursor and, on the first page, the list's total.

    Raises:
        HTTPException: 400 when the cursor is malformed or was issued to another org.
    """
    try:
        start_key: dict[str, Any] | None = decode_start_key(cursor, scope=org_id)
    except InvalidStartKey as error:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_CURSOR, str(error)) from error
    pages, last_key = repository.list_page(org_id, limit=limit, start_key=start_key)
    page = PageResult(items=pages, next_cursor=encode_start_key(last_key, scope=org_id))
    return StatusPagePage.from_result(
        page, request_cursor=cursor, total=partial(repository.total, org_id), include_total=include_total
    )


@router.get("/{page_id}")
def get_status_page(page_id: str, org_id: OrgId, repository: Repo, domains: Domains, now: Now) -> StatusPageDetail:
    """Read one of the caller's status pages, with the state of its custom domain.

    `custom_domain_status` is null without a custom domain, and also when there is one but
    DNS or its certificate could not be checked. The first read that finds the domain's CNAME
    pointing at the page starts routing it.

    Args:
        page_id: The page.
        org_id: The caller's org.
        repository: The status page repository.
        domains: The custom domain reporter.
        now: The current time.

    Returns:
        The page.

    Raises:
        HTTPException: 404 when the org holds no page by that id.
    """
    detail = domains.describe(_found(repository, org_id, page_id), repository, now)
    if detail is None:
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Status page not found.")
    return detail


@router.patch("/{page_id}")
def update_status_page(  # noqa: PLR0913
    page_id: str, body: StatusPageUpdate, *, org_id: OrgId, repository: Repo, plans: Plans, hosts: Hosts, now: Now
) -> StatusPage:
    """Change a page, provided it is still at the version the caller read, and reroute its hostnames.

    Args:
        page_id: The page.
        body: The fields to change and the version they were based on.
        org_id: The caller's org.
        repository: The status page repository.
        plans: The plan reader.
        hosts: The host router.
        now: The current time.

    Returns:
        The updated page.

    Raises:
        HTTPException: 404 when absent, 409 on a stale version or a taken slug or domain,
            403 for a custom domain on Free and 422 for one under the status domain.
    """
    current = _found(repository, org_id, page_id)
    if body.version != current.version:
        raise _write_refusal(StatusPageConflictError())
    changes: dict[str, object] = body.model_dump(
        exclude={"version", "components", "theme", "custom_domain"}, exclude_none=True
    )
    if body.components is not None:
        changes["components"] = tuple(body.components)
    if body.theme is not None:
        changes["theme"] = body.theme
    if body.changes_custom_domain and body.custom_domain != current.custom_domain:
        _gate(plans, hosts, org_id, body.custom_domain)
        changes["custom_domain"] = body.custom_domain
        changes["custom_domain_verified_at"] = None
    changes["version"] = current.version + 1
    changes["updated_at"] = now
    updated = current.model_copy(update=changes)
    try:
        repository.replace(updated, previous=current)
    except (StatusPageConflictError, SlugTakenError, DomainTakenError) as error:
        raise _write_refusal(error) from error
    hosts.sync(previous=current, current=updated)
    _log_domain_change(current, updated)
    return updated


@router.delete("/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_status_page(page_id: str, org_id: OrgId, repository: Repo, hosts: Hosts) -> Response:
    """Delete one of the caller's status pages, release its slug and domain and drop their routes.

    Args:
        page_id: The page.
        org_id: The caller's org.
        repository: The status page repository.
        hosts: The host router.

    Returns:
        An empty 204.

    Raises:
        HTTPException: 404 when the org holds no page by that id, 409 when it changed since.
    """
    current = _found(repository, org_id, page_id)
    try:
        repository.remove(current)
    except StatusPageConflictError as error:
        raise _write_refusal(error) from error
    hosts.sync(previous=current, current=None)
    _log_domain_change(current, None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
