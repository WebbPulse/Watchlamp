"""The monitors router: tenant-scoped CRUD at `/v1/monitors`.

The org every route acts in is the one the verified credential is bound to, never one the
client names, so no request can reach another org's monitors. A monitor id from another
org reads as not found, which keeps ids in one org from confirming anything about another.

Custom header values are sealed on create and PATCH, bound to the org and monitor from the
request, and no response ever carries one: every read shows them redacted.
"""

from datetime import UTC, date, datetime
from functools import partial
from typing import Annotated, Final, Self, get_args

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from webbpulse.dynamodb import InvalidStartKey, decode_start_key, encode_start_key, now_iso
from webbpulse.identity.crypto import MasterKeyUnavailable, SealedSecret, SecretEnvelope
from webbpulse.listing import ListTotal, PagedResponse
from webbpulse.pagination import PageResult

from app.crypto import master_key_source
from app.domains.checks.models import CheckConfig, Outcome
from app.domains.checks.results import ResultEntry, ResultQuery, ResultRepository, result_repository
from app.domains.incidents.repository import incident_repository
from app.domains.monitors import service
from app.domains.monitors.listing import STATE_RANKS, MonitorFilter, MonitorListing, MonitorPosition
from app.domains.monitors.models import Monitor, MonitorCreate, MonitorStatus, MonitorUpdate, StoredMonitor
from app.domains.monitors.plans import PlanLimitExceededError, check_interval
from app.domains.monitors.repository import (
    MonitorConflictError,
    MonitorRepository,
    monitor_repository,
)
from app.domains.monitors.secrets import (
    MissingHeaderValueError,
    MovedHeaderValueError,
    monitor_header_envelope,
    refuse_moved_values,
    seal_headers,
)
from app.domains.monitors.shards import ShardMembership, shard_membership
from app.domains.monitors.uptime import MonitorUptime
from app.domains.statuspages.rollups import RollupRepository, rollup_repository
from app.domains.statuspages.uptime import HISTORY_DAYS
from app.settings import get_settings
from app.tenancy import current_org

DEFAULT_PAGE_SIZE: Final = 50
MAX_PAGE_SIZE: Final = 100
PLAN_LIMIT: Final = "PLAN_LIMIT_EXCEEDED"
NOT_FOUND: Final = "NOT_FOUND"
VERSION_CONFLICT: Final = "VERSION_CONFLICT"
INVALID_CURSOR: Final = "INVALID_CURSOR"
INVALID_HEADERS: Final = "INVALID_HEADERS"
SECRETS_UNAVAILABLE: Final = "SECRETS_UNAVAILABLE"
ANY_STATE: Final = "|".join(get_args(MonitorStatus))
STATES_PATTERN: Final = f"^({ANY_STATE})(,({ANY_STATE}))*$"
"""One or more monitor states, separated by commas."""
MAX_SEARCH_LENGTH: Final = 200


class MonitorPage(PagedResponse[Monitor]):
    """One page of monitors, the cursor for the next and, on the first page, the exact total."""


class CheckResultPage(PagedResponse[ResultEntry]):
    """One page of check results, the cursor for the next and, on the first page, the total."""


class MonitorListParams(BaseModel):
    """The query parameters that choose which of the caller's monitors to list.

    Attributes:
        state: Only monitors in one of these states, separated by commas.
        q: Only monitors whose name or URL contains this, without case.
        limit: The page size.
        cursor: The `next_cursor` of the previous page, or None for the first.
        include_total: Whether to count the monitors on the first page.
    """

    model_config = ConfigDict(frozen=True)

    state: str | None = Field(default=None, pattern=STATES_PATTERN, max_length=200, examples=["down,degraded"])
    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SEARCH_LENGTH)] | None = (
        None
    )
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    cursor: str | None = Field(default=None, max_length=4096)
    include_total: bool = True

    def only(self) -> MonitorFilter:
        """Return the filter to list by.

        Returns:
            The monitor filter.
        """
        asked = self.state.split(",") if self.state is not None else []
        return MonitorFilter(states=frozenset(state for state in STATE_RANKS if state in asked), text=self.q)


class ResultListParams(BaseModel):
    """The query parameters that choose which of a monitor's results to list.

    Attributes:
        outcome: Only results with this outcome.
        region: Only results from this region.
        since: Only checks that ran at or after this moment, sent as `from`.
        until: Only checks that ran at or before this moment, sent as `to`.
        limit: The page size.
        cursor: The `next_cursor` of the previous page, or None for the first.
        include_total: Whether to count the results on the first page.
    """

    model_config = ConfigDict(frozen=True)

    outcome: Outcome | None = None
    region: str | None = Field(default=None, pattern=r"^[a-z0-9-]{1,32}$")
    since: AwareDatetime | None = Field(default=None, alias="from")
    until: AwareDatetime | None = Field(default=None, alias="to")
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    cursor: str | None = Field(default=None, max_length=4096)
    include_total: bool = True

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        """Reject a window whose bounds are reversed.

        Returns:
            The validated parameters.

        Raises:
            ValueError: When `from` is after `to`.
        """
        if self.since is not None and self.until is not None and self.since > self.until:
            msg = "from must not be after to"
            raise ValueError(msg)
        return self

    def query(self) -> ResultQuery:
        """Return the window and filters to read.

        Returns:
            The result query.
        """
        return ResultQuery(outcome=self.outcome, region=self.region, since=self.since, until=self.until)


router = APIRouter(prefix="/v1/monitors", tags=["monitors"])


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


def get_repository() -> MonitorRepository:
    """Return the monitor repository for the process settings.

    Returns:
        The repository.
    """
    return monitor_repository(get_settings())


def get_listing() -> MonitorListing:
    """Return the monitor listing for the process settings.

    Returns:
        The listing over the stored monitors and their recorded health.
    """
    settings = get_settings()
    return MonitorListing(monitor_repository(settings), incident_repository(settings))


def get_result_repository() -> ResultRepository:
    """Return the check result repository for the process settings.

    Returns:
        The repository.
    """
    return result_repository(get_settings())


def get_rollup_repository() -> RollupRepository:
    """Return the daily rollup repository for the process settings.

    Returns:
        The repository.
    """
    return rollup_repository(get_settings())


def get_today() -> date:
    """Return the current UTC day, a seam tests override.

    Returns:
        Today.
    """
    return datetime.now(UTC).date()


def get_shard_membership() -> ShardMembership:
    """Return the shard membership the write path notifies.

    Returns:
        The scheduled membership, or the no-op one where no scheduler is configured.
    """
    return shard_membership(get_settings())


def get_header_envelope() -> SecretEnvelope:
    """Return the envelope that seals custom header values, keyed by the process settings.

    Returns:
        The monitor header envelope.
    """
    return monitor_header_envelope(master_key_source(get_settings()))


OrgId = Annotated[str, Depends(current_org)]
Repo = Annotated[MonitorRepository, Depends(get_repository)]
Listing = Annotated[MonitorListing, Depends(get_listing)]
Results = Annotated[ResultRepository, Depends(get_result_repository)]
Rollups = Annotated[RollupRepository, Depends(get_rollup_repository)]
Today = Annotated[date, Depends(get_today)]
Shards = Annotated[ShardMembership, Depends(get_shard_membership)]
Envelope = Annotated[SecretEnvelope, Depends(get_header_envelope)]


def _found(repository: MonitorRepository, org_id: str, monitor_id: str) -> StoredMonitor:
    """Read one of the org's monitors or refuse with 404.

    Args:
        repository: The monitor repository.
        org_id: The org.
        monitor_id: The monitor.

    Returns:
        The stored monitor.

    Raises:
        HTTPException: 404 when the org holds no monitor by that id.
    """
    stored = repository.find(org_id, monitor_id)
    if stored is None:
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Monitor not found.")
    return stored


def _header_refusal(error: MissingHeaderValueError | MasterKeyUnavailable) -> HTTPException:
    """Turn a header value that cannot be sealed into its refusal.

    Args:
        error: Why it cannot be sealed.

    Returns:
        A 422 for a redacted header with no stored value, a 503 when no master key is available.
    """
    if isinstance(error, MissingHeaderValueError):
        return _error(status.HTTP_422_UNPROCESSABLE_CONTENT, INVALID_HEADERS, str(error))
    message = "Header values cannot be stored right now."
    return _error(status.HTTP_503_SERVICE_UNAVAILABLE, SECRETS_UNAVAILABLE, message)


def _moved_refusal(error: MovedHeaderValueError) -> HTTPException:
    """Turn stored header values kept across an origin change into a 422 on the headers field.

    Args:
        error: Which headers need a new value, and why.

    Returns:
        The exception to raise, with `details` shaped as a validation error's.
    """
    message = str(error)
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={
            "message": message,
            "error_code": INVALID_HEADERS,
            "details": [{"field": "check.headers", "message": message, "type": "moved_header_value"}],
        },
    )


def _sealed(
    envelope: SecretEnvelope,
    check: CheckConfig,
    *,
    org_id: str,
    monitor_id: str,
    stored: StoredMonitor,
) -> dict[str, SealedSecret]:
    """Seal a replacement check's header values, refusing what cannot be sealed or kept.

    Args:
        envelope: The monitor header envelope.
        check: The check from the request.
        org_id: The caller's org.
        monitor_id: The monitor from the request.
        stored: The monitor as it is stored.

    Returns:
        The sealed value of each header, by name.

    Raises:
        HTTPException: 422 for a redacted header with no stored value or on a URL with a new
            origin, 503 when no master key is available.
    """
    try:
        refuse_moved_values(check.headers, current=stored.monitor.check.url, target=check.url)
        return seal_headers(envelope, check.headers, org_id=org_id, monitor_id=monitor_id, stored=stored.sealed_headers)
    except MovedHeaderValueError as error:
        raise _moved_refusal(error) from error
    except (MissingHeaderValueError, MasterKeyUnavailable) as error:
        raise _header_refusal(error) from error


def _plan_refusal(error: Exception) -> HTTPException:
    """Turn a plan limit into its 403.

    Args:
        error: The limit that was hit.

    Returns:
        The exception to raise.
    """
    return _error(status.HTTP_403_FORBIDDEN, PLAN_LIMIT, str(error) or "The plan's monitor limit is reached.")


@router.post("", status_code=status.HTTP_201_CREATED)
def create_monitor(body: MonitorCreate, org_id: OrgId, repository: Repo, shards: Shards, envelope: Envelope) -> Monitor:
    """Create a monitor in the caller's org, within its plan's quota and interval.

    Args:
        body: The monitor to create.
        org_id: The caller's org.
        repository: The monitor repository.
        shards: The shard membership to join an active monitor to.
        envelope: The envelope sealing its header values.

    Returns:
        The created monitor, with its header values redacted.

    Raises:
        HTTPException: 403 when the plan's quota or minimum interval refuses it, 422 for a
            redacted header value, and 503 when header values cannot be sealed.
    """
    try:
        return service.create_monitor(repository, shards, envelope, org_id=org_id, body=body)
    except PlanLimitExceededError as error:
        raise _plan_refusal(error) from error
    except (MissingHeaderValueError, MasterKeyUnavailable) as error:
        raise _header_refusal(error) from error


@router.get("")
def list_monitors(params: Annotated[MonitorListParams, Query()], org_id: OrgId, listing: Listing) -> MonitorPage:
    """List the caller's monitors one page at a time, problems first.

    Down monitors come first, then degraded, then up, then paused ones and those waiting on
    their first check, each group by name without case. Following the cursor returns every
    monitor that keeps its state and name exactly once. One that goes down after the first
    page was read moves ahead of the cursor, so read the first page again to see it.

    `state` and `q` narrow the list, and the total then counts only the monitors that match.
    A cursor resumes only the filter it was issued for.

    Args:
        params: The filters and the page to read.
        org_id: The caller's org.
        listing: The monitors with their current state, in order, and their count.

    Returns:
        One page of monitors, with header values redacted, the next cursor and, on the first page, the list's total.

    Raises:
        HTTPException: 400 when the cursor is malformed or was issued to another org or filter.
    """
    only = params.only()
    filtered = only.scope()
    scope = f"{org_id}#{filtered}" if filtered else org_id
    try:
        start_key = decode_start_key(params.cursor, scope=scope)
        after = MonitorPosition.from_key(start_key) if start_key is not None else None
    except InvalidStartKey as error:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_CURSOR, str(error)) from error
    listed = listing.page(org_id, limit=params.limit, after=after, only=only)
    last = listed.resume_after
    page = PageResult(
        items=[monitor.redacted() for monitor in listed.monitors],
        next_cursor=encode_start_key(last.to_key() if last is not None else None, scope=scope),
    )
    return MonitorPage.from_result(
        page,
        request_cursor=params.cursor,
        total=partial(ListTotal.exact, listed.matching) if filtered else partial(listing.total, org_id),
        include_total=params.include_total,
    )


@router.get("/{monitor_id}")
def get_monitor(monitor_id: str, org_id: OrgId, repository: Repo, listing: Listing) -> Monitor:
    """Read one of the caller's monitors.

    Args:
        monitor_id: The monitor.
        org_id: The caller's org.
        repository: The monitor repository.
        listing: Reads the monitor's current state.

    Returns:
        The monitor, with its header values redacted.
    """
    return listing.with_status(_found(repository, org_id, monitor_id).monitor)


@router.get("/{monitor_id}/results")
def list_monitor_results(
    monitor_id: str,
    params: Annotated[ResultListParams, Query()],
    *,
    org_id: OrgId,
    repository: Repo,
    results: Results,
) -> CheckResultPage:
    """List one monitor's stored check results one page at a time, newest first.

    Results are kept for 30 days. An outcome or region filter can answer a page shorter than
    `limit`, even an empty one, that still carries a `next_cursor`: keep following it until
    it is null.

    Args:
        monitor_id: The monitor.
        params: The filters, the time window and the page to read.
        org_id: The caller's org.
        repository: The monitor repository.
        results: The check result repository.

    Returns:
        One page of results, the next cursor and, on the first page, the total, a lower
        bound when there are too many to count.

    Raises:
        HTTPException: 404 when the org holds no monitor by that id, 400 when the cursor is
            malformed or was issued for another org, monitor, window or filter.
    """
    _found(repository, org_id, monitor_id)
    query = params.query()
    scope = f"{org_id}#{monitor_id}#{query.scope()}"
    try:
        start_key = decode_start_key(params.cursor, scope=scope)
    except InvalidStartKey as error:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_CURSOR, str(error)) from error
    stored, last_key = results.page(org_id, monitor_id, query, limit=params.limit, start_key=start_key)
    page = PageResult(
        items=[ResultEntry.from_stored(entry) for entry in stored],
        next_cursor=encode_start_key(last_key, scope=scope),
    )
    return CheckResultPage.from_result(
        page,
        request_cursor=params.cursor,
        total=partial(results.total, org_id, monitor_id, query),
        include_total=params.include_total,
    )


@router.get("/{monitor_id}/uptime")
def get_monitor_uptime(  # noqa: PLR0913
    monitor_id: str,
    days: Annotated[int, Query(ge=1, le=HISTORY_DAYS)] = HISTORY_DAYS,
    *,
    org_id: OrgId,
    repository: Repo,
    rollups: Rollups,
    today: Today,
) -> MonitorUptime:
    """Return one monitor's uptime and response times for each of the last UTC days.

    Every day asked for is listed, oldest first, ending with today, which is `partial`. A day
    with no checks has a null `uptime`. Checks inside a maintenance window are not counted.
    Percentiles are estimates, and null on a day with no response times.

    Args:
        monitor_id: The monitor.
        days: How many days, counting today.
        org_id: The caller's org.
        repository: The monitor repository.
        rollups: The daily rollup repository.
        today: The current UTC day.

    Returns:
        The days.

    Raises:
        HTTPException: 404 when the org holds no monitor by that id.
    """
    _found(repository, org_id, monitor_id)
    return MonitorUptime.from_history(rollups.performance(org_id, monitor_id, today, days), today=today, days=days)


@router.patch("/{monitor_id}")
def update_monitor(  # noqa: PLR0913
    monitor_id: str,
    body: MonitorUpdate,
    *,
    org_id: OrgId,
    repository: Repo,
    listing: Listing,
    shards: Shards,
    envelope: Envelope,
) -> Monitor:
    """Change a monitor, provided it is still at the version the caller read.

    Pausing takes the monitor out of its shard and resuming puts it back. Changing an
    active monitor's interval moves it to a shard for the new interval. Stored header values
    are not kept when the URL's scheme, host or port changes: send every header's value
    again, or leave the header out.

    Args:
        monitor_id: The monitor.
        body: The fields to change and the version they were based on.
        org_id: The caller's org.
        repository: The monitor repository.
        listing: Reads the updated monitor's current state.
        shards: The shard membership to notify on pause, resume and interval changes.
        envelope: The envelope sealing replacement header values.

    Returns:
        The updated monitor, with its header values redacted.

    Raises:
        HTTPException: 404 when absent, 409 on a stale version, 403 for an interval the
            plan refuses, 422 for a redacted header with no stored value or on a URL with
            a new origin, and 503 when header values cannot be sealed.
    """
    stored = _found(repository, org_id, monitor_id)
    current = stored.monitor
    if body.version != current.version:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The monitor changed since it was read.")
    if body.interval_s is not None:
        try:
            check_interval(repository.plan(org_id), body.interval_s)
        except PlanLimitExceededError as error:
            raise _plan_refusal(error) from error
    changes: dict[str, object] = body.model_dump(exclude={"version", "check"}, exclude_none=True)
    sealed = dict(stored.sealed_headers)
    if body.check is not None:
        sealed = _sealed(envelope, body.check, org_id=org_id, monitor_id=monitor_id, stored=stored)
        changes["check"] = body.check
    paused = body.paused if body.paused is not None else current.paused
    if paused != current.paused:
        changes["state"] = "paused" if paused else "pending"
    changes["version"] = current.version + 1
    changes["updated_at"] = now_iso()
    updated = current.model_copy(update=changes)
    try:
        repository.replace(updated, sealed, expected_version=current.version)
    except MonitorConflictError as error:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The monitor changed since it was read.") from error
    if paused and not current.paused:
        shards.leave(current)
    elif current.paused and not paused:
        shards.join(updated)
    elif not paused and updated.interval_s != current.interval_s:
        shards.leave(current)
        shards.join(updated)
    return listing.with_status(updated).redacted()


@router.delete("/{monitor_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_monitor(monitor_id: str, org_id: OrgId, repository: Repo, shards: Shards) -> Response:
    """Delete one of the caller's monitors and take it out of its shard.

    Args:
        monitor_id: The monitor.
        org_id: The caller's org.
        repository: The monitor repository.
        shards: The shard membership to remove it from.

    Returns:
        An empty 204.

    Raises:
        HTTPException: 404 when the org holds no monitor by that id.
    """
    current = _found(repository, org_id, monitor_id).monitor
    if not repository.remove(org_id, monitor_id):
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Monitor not found.")
    if not current.paused:
        shards.leave(current)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
