"""The Linear install routes: start the OAuth install, take Linear's redirect, and finish it.

An install runs in three steps. A signed-in tenant asks for the authorize URL, which carries
a `state` signed for their org. Linear sends the browser back to the public callback, which
only forwards `code` and `state` to the dashboard and never trades the code itself: the
dashboard then posts them back as the signed-in tenant, and the code is exchanged only when
the state names that caller's org. A code captured from someone else's browser therefore
cannot attach a Linear workspace to another org.

The finished install is a `linear` alert sink holding the sealed token pair. When the app
sees exactly one team, the sink routes there and is enabled; otherwise it waits, disabled,
for the tenant to pick a team from the list this router serves.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Final
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, ValidationError
from webbpulse.dynamodb import new_ulid, now_iso
from webbpulse.identity.crypto import MasterKeyUnavailable

from app.domains.alerts.linear import (
    LinearTeam,
    build_authorize_url,
    build_teams_request,
    issue_install_state,
    parse_linear_query,
    teams_from,
    verify_install_state,
)
from app.domains.alerts.linear_client import (
    LinearApp,
    LinearAuthError,
    LinearHttp,
    LinearSession,
    LinearTokens,
    LinearUnavailableError,
    linear_app,
    linear_state_key,
)
from app.domains.alerts.records import AlertSink, SinkName, StoredSink
from app.domains.alerts.repository import SinkConflictError, SinkLimitExceededError
from app.domains.alerts.router import (
    NOT_FOUND,
    SINK_LIMIT,
    VERSION_CONFLICT,
    OrgId,
    Repo,
    Sealer,
    _error,
    _found,
    _opened,
    _seal,
)
from app.domains.alerts.secret_store import SealedSinkSecretStore
from app.domains.alerts.sinks.linear import LinearConfig
from app.settings import get_settings

if TYPE_CHECKING:
    from app.domains.alerts.records import SinkType

LINEAR_UNAVAILABLE: Final = "LINEAR_UNAVAILABLE"
INVALID_STATE: Final = "INVALID_STATE"
INVALID_CODE: Final = "INVALID_CODE"
LINEAR_FAILED: Final = "LINEAR_FAILED"
LINEAR_TYPE: Final[SinkType] = "linear"
CALLBACK_PATH: Final = "/integrations/linear/callback"
MAX_PARAM: Final = 2048


class LinearInstallStart(BaseModel):
    """Where to send the browser to install Watchlamp in Linear.

    Attributes:
        authorize_url: Linear's consent screen, carrying a signed `state` for the caller's org.
    """

    authorize_url: str


class LinearInstallComplete(BaseModel):
    """What Linear redirected back with, relayed by the dashboard.

    Attributes:
        code: The authorization code.
        state: The signed `state` the install started with.
        name: The new sink's label.
    """

    code: str = Field(min_length=1, max_length=MAX_PARAM)
    state: str = Field(min_length=1, max_length=MAX_PARAM)
    name: SinkName = "Linear"


class LinearInstallResult(BaseModel):
    """The finished install.

    Attributes:
        sink: The new sink, enabled only when its team was chosen for it.
        teams: The teams the install can route to.
    """

    sink: AlertSink
    teams: list[LinearTeam]


class LinearTeamList(BaseModel):
    """The teams a sink's install can route to."""

    items: list[LinearTeam]


router = APIRouter(prefix="/v1/integrations/linear", tags=["integrations"])


def get_linear_app() -> LinearApp:
    """Return the Linear OAuth app the process settings configure.

    Returns:
        The app.
    """
    return linear_app(get_settings())


def get_linear_http() -> LinearHttp:
    """Return the Linear HTTP client, the seam tests pin.

    Returns:
        A client over the network.
    """
    return LinearHttp()


def get_state_key() -> str | None:
    """Return the key OAuth `state` values are signed with.

    Returns:
        The key, or None when the master key cannot be read.
    """
    try:
        return linear_state_key(get_settings())
    except MasterKeyUnavailable:
        return None


def get_dashboard_url() -> str:
    """Return the dashboard origin the callback forwards the browser to.

    Returns:
        The origin, empty when none is configured.
    """
    return get_settings().dashboard_url


App = Annotated[LinearApp, Depends(get_linear_app)]
Http = Annotated[LinearHttp, Depends(get_linear_http)]
StateKey = Annotated[str | None, Depends(get_state_key)]
DashboardUrl = Annotated[str, Depends(get_dashboard_url)]


def _now() -> int:
    """Return the current Unix time.

    Returns:
        Seconds since the epoch.
    """
    return int(_clock().timestamp())


def _clock() -> datetime:
    """Return the current time in UTC.

    Returns:
        Now.
    """
    return datetime.now(UTC)


async def _teams(session: LinearSession) -> list[LinearTeam]:
    """List the teams a session's install can see.

    Args:
        session: The install's session.

    Returns:
        The teams, ordered by key.

    Raises:
        HTTPException: 502 when Linear refuses or fails.
    """
    try:
        reply = await session.query(build_teams_request())
    except (LinearUnavailableError, LinearAuthError) as error:
        raise _error(status.HTTP_502_BAD_GATEWAY, LINEAR_FAILED, f"Linear could not list teams: {error}") from None
    result = parse_linear_query(reply.status_code, reply.content, reply.headers, _clock())
    if result.outcome != "success" or result.data is None:
        message = f"Linear could not list teams ({result.error})."
        raise _error(status.HTTP_502_BAD_GATEWAY, LINEAR_FAILED, message)
    try:
        return list(teams_from(result.data))
    except ValidationError:
        raise _error(status.HTTP_502_BAD_GATEWAY, LINEAR_FAILED, "Linear's team list could not be read.") from None


@router.post("/install")
def start_install(org_id: OrgId, app: App, state_key: StateKey) -> LinearInstallStart:
    """Start installing Watchlamp in the caller's Linear workspace.

    Args:
        org_id: The caller's org.
        app: The Linear OAuth app.
        state_key: The key `state` is signed with.

    Returns:
        The consent screen URL.

    Raises:
        HTTPException: 503 when the app or the signing key is not configured.
    """
    if not app.client_id or not app.redirect_uri:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, LINEAR_UNAVAILABLE, "The Linear integration is not configured."
        )
    if state_key is None:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, LINEAR_UNAVAILABLE, "The Linear install cannot be signed right now."
        )
    state = issue_install_state(state_key, org_id, _now())
    return LinearInstallStart(authorize_url=build_authorize_url(app.client_id, app.redirect_uri, state))


@router.get("/callback", status_code=status.HTTP_303_SEE_OTHER, response_class=RedirectResponse)
def install_callback(
    dashboard_url: DashboardUrl,
    code: Annotated[str | None, Query(max_length=MAX_PARAM)] = None,
    state: Annotated[str | None, Query(max_length=MAX_PARAM)] = None,
    error: Annotated[str | None, Query(max_length=MAX_PARAM)] = None,
) -> RedirectResponse:
    """Take Linear's redirect and forward it, unredeemed, to the dashboard.

    Args:
        dashboard_url: The dashboard origin.
        code: The authorization code, when the tenant consented.
        state: The signed `state` the install started with.
        error: Linear's error, when the tenant declined or Linear failed.

    Returns:
        A 303 to the dashboard's Linear callback page carrying the same parameters in the URL
        fragment, so the code never reaches the dashboard's host or its logs.

    Raises:
        HTTPException: 503 when no dashboard URL is configured.
    """
    if not dashboard_url:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, LINEAR_UNAVAILABLE, "The Linear integration is not configured."
        )
    params = {name: value for name, value in (("code", code), ("state", state), ("error", error)) if value}
    target = f"{dashboard_url.rstrip('/')}{CALLBACK_PATH}#{urlencode(params)}"
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)


@router.post("/complete", status_code=status.HTTP_201_CREATED)
async def complete_install(  # noqa: PLR0913
    body: LinearInstallComplete,
    *,
    org_id: OrgId,
    app: App,
    http: Http,
    state_key: StateKey,
    repository: Repo,
    sealer: Sealer,
) -> LinearInstallResult:
    """Finish the install: redeem the code for the caller's org and store the sink.

    Args:
        body: The code and state Linear redirected back with.
        org_id: The caller's org.
        app: The Linear OAuth app.
        http: Sends requests to Linear.
        state_key: The key `state` is signed with.
        repository: The sink repository.
        sealer: Seals the tokens.

    Returns:
        The new sink and the teams it can route to.

    Raises:
        HTTPException: 400 for a state not signed for this org or a refused code, 502 when
            Linear fails, 503 when the integration is not configured, 409 past the sink limit.
    """
    if state_key is None:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, LINEAR_UNAVAILABLE, "The Linear install cannot be verified right now."
        )
    verification = verify_install_state(body.state, state_key, _now())
    if verification.result != "valid" or verification.claims is None or verification.claims.org_id != org_id:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_STATE, "The install link is invalid or expired.")
    try:
        result = await http.exchange(app, body.code, _now())
    except LinearUnavailableError as error:
        raise _error(status.HTTP_503_SERVICE_UNAVAILABLE, LINEAR_UNAVAILABLE, error.detail) from None
    if result.outcome != "success" or result.access_token is None:
        if result.error == "invalid_grant":
            raise _error(status.HTTP_400_BAD_REQUEST, INVALID_CODE, "Linear refused the authorization code.")
        message = f"Linear could not finish the install ({result.error})."
        raise _error(status.HTTP_502_BAD_GATEWAY, LINEAR_FAILED, message)
    tokens = LinearTokens(result.access_token, result.refresh_token)
    now = now_iso()
    sink = AlertSink(
        sink_id=new_ulid(),
        org_id=org_id,
        name=body.name,
        type=LINEAR_TYPE,
        enabled=False,
        config=LinearConfig().public(),
        secrets_set=tuple(sorted(tokens.secrets())),
        version=1,
        created_at=now,
        updated_at=now,
    )
    session = LinearSession(http, app=app, sink=sink, tokens=tokens, store=None, clock=_clock)
    teams = await _teams(session)
    if len(teams) == 1:
        config = LinearConfig(team_id=teams[0].id)
        sink = sink.model_copy(update={"enabled": True, "config": config.public()})
    try:
        repository.create(StoredSink(sink=sink, sealed=_seal(sealer, sink, tokens.secrets())))
    except SinkLimitExceededError:
        raise _error(status.HTTP_409_CONFLICT, SINK_LIMIT, "The org has the most alert sinks it may.") from None
    except SinkConflictError:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The alert sink already exists.") from None
    return LinearInstallResult(sink=sink, teams=teams)


@router.get("/sinks/{sink_id}/teams")
async def list_teams(  # noqa: PLR0913
    sink_id: str, *, org_id: OrgId, app: App, http: Http, repository: Repo, sealer: Sealer
) -> LinearTeamList:
    """List the teams a Linear sink's install can route to.

    Args:
        sink_id: The sink.
        org_id: The caller's org.
        app: The Linear OAuth app, for refreshing the token.
        http: Sends requests to Linear.
        repository: The sink repository.
        sealer: Opens the tokens and seals refreshed ones.

    Returns:
        The teams, ordered by key.

    Raises:
        HTTPException: 404 when the org holds no Linear sink by that id, 502 when Linear fails.
    """
    stored = _found(repository, org_id, sink_id)
    if stored.sink.type != LINEAR_TYPE:
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Linear sink not found.")
    secrets = _opened(sealer, stored)
    access = secrets.get("access_token")
    if access is None:
        raise _error(status.HTTP_502_BAD_GATEWAY, LINEAR_FAILED, "The Linear install holds no token.")
    tokens = LinearTokens(access, secrets.get("refresh_token"))
    store = SealedSinkSecretStore(repository, sealer)
    session = LinearSession(http, app=app, sink=stored.sink, tokens=tokens, store=store, clock=_clock)
    return LinearTeamList(items=await _teams(session))
