"""The alert sinks router: tenant-scoped CRUD at `/v1/alert-sinks`, and delivery records.

The org every route acts in is the one the verified credential is bound to, so no request
can reach another org's sinks. A sink's secrets are sealed on create and update, bound to
the org, the sink and the field, and no response ever carries one: a read names which are
set. A webhook URL is vetted by the SSRF guard, DNS included, before it is saved.
"""

from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ValidationError
from webbpulse.dynamodb import new_ulid, now_iso
from webbpulse.identity.crypto import MasterKeyUnavailable, SealedSecret

from app.domains.alerts.records import (
    AlertSink,
    DeliveryRecord,
    SinkConfigBody,
    SinkCreate,
    SinkType,
    SinkUpdate,
    StoredSink,
)
from app.domains.alerts.registry import SinkConfig, SinkPlugin, SinkRegistry, default_registry
from app.domains.alerts.repository import (
    AlertSinkRepository,
    SinkConflictError,
    SinkLimitExceededError,
    alert_sink_repository,
)
from app.domains.alerts.sealing import SinkSealer, sink_sealer
from app.domains.checks.ssrf import Resolver, system_resolver
from app.settings import get_settings
from app.tenancy import current_org

NOT_FOUND: Final = "NOT_FOUND"
VERSION_CONFLICT: Final = "VERSION_CONFLICT"
INVALID_CONFIG: Final = "INVALID_CONFIG"
TARGET_REJECTED: Final = "TARGET_REJECTED"
SINK_TYPE_UNAVAILABLE: Final = "SINK_TYPE_UNAVAILABLE"
SINK_LIMIT: Final = "SINK_LIMIT_EXCEEDED"
SECRETS_UNAVAILABLE: Final = "SECRETS_UNAVAILABLE"


class AlertSinkList(BaseModel):
    """Every sink in the caller's org."""

    items: list[AlertSink]


class DeliveryRecordList(BaseModel):
    """Every delivery record of one incident."""

    items: list[DeliveryRecord]


router = APIRouter(prefix="/v1/alert-sinks", tags=["alert-sinks"])
deliveries_router = APIRouter(prefix="/v1/incidents", tags=["alert-sinks"])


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


def get_repository() -> AlertSinkRepository:
    """Return the alert sink repository for the process settings.

    Returns:
        The repository.
    """
    return alert_sink_repository(get_settings())


def get_sealer() -> SinkSealer:
    """Return the sealer for sink secrets, keyed by the process settings.

    Returns:
        The sealer.
    """
    return sink_sealer(get_settings())


def get_registry() -> SinkRegistry:
    """Return the registry of sink types.

    Returns:
        The process-wide registry.
    """
    return default_registry()


def get_resolver() -> Resolver:
    """Return the resolver the SSRF guard vets targets with, the seam tests pin.

    Returns:
        The system resolver.
    """
    return system_resolver


OrgId = Annotated[str, Depends(current_org)]
Repo = Annotated[AlertSinkRepository, Depends(get_repository)]
Sealer = Annotated[SinkSealer, Depends(get_sealer)]
Registry = Annotated[SinkRegistry, Depends(get_registry)]
ResolverDep = Annotated[Resolver, Depends(get_resolver)]


def _found(repository: AlertSinkRepository, org_id: str, sink_id: str) -> StoredSink:
    """Read one of the org's sinks or refuse with 404.

    Args:
        repository: The sink repository.
        org_id: The org.
        sink_id: The sink.

    Returns:
        The stored sink.

    Raises:
        HTTPException: 404 when the org holds no sink by that id.
    """
    stored = repository.find(org_id, sink_id)
    if stored is None:
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Alert sink not found.")
    return stored


def _plugin(registry: SinkRegistry, sink_type: SinkType) -> SinkPlugin:
    """Return the plugin for a sink type or refuse one no module registers yet.

    Args:
        registry: The sink types.
        sink_type: The requested type.

    Returns:
        The plugin.

    Raises:
        HTTPException: 422 when the type is not available.
    """
    plugin = registry.get(sink_type)
    if plugin is None:
        raise _error(
            status.HTTP_422_UNPROCESSABLE_CONTENT, SINK_TYPE_UNAVAILABLE, f"Sink type {sink_type} is not available yet."
        )
    return plugin


def _validation_message(error: ValidationError) -> str:
    """Summarize a validation error without echoing any input, which may be a secret.

    Args:
        error: The error.

    Returns:
        Each failing location and its message.
    """
    return "; ".join(
        f"{'.'.join(str(part) for part in detail['loc']) or 'config'}: {detail['msg']}"
        for detail in error.errors(include_input=False, include_url=False)
    )


async def _prepared(
    plugin: SinkPlugin, raw: SinkConfigBody, kept_secrets: dict[str, str], resolver: Resolver
) -> SinkConfig:
    """Validate a configuration, fill in the secrets it keeps, and vet its targets.

    Args:
        plugin: The sink type's plugin.
        raw: The configuration as given.
        kept_secrets: The stored secrets a field left out keeps, opened.
        resolver: Resolves hostnames for the SSRF guard.

    Returns:
        The complete configuration.

    Raises:
        HTTPException: 422 when it is invalid, misses a secret, or names a refused target.
    """
    try:
        given = plugin.config_model.model_validate(raw)
        config = plugin.config_model.from_stored(given.public(), {**kept_secrets, **given.secret_values()})
    except ValidationError as error:
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, INVALID_CONFIG, _validation_message(error)) from None
    missing = [name for name in config.secret_fields if name not in config.secret_values()]
    if missing:
        message = f"Missing {', '.join(missing)}."
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, INVALID_CONFIG, message)
    try:
        await config.vet(resolver)
    except ValueError as error:
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, TARGET_REJECTED, str(error)) from None
    return config


def _seal(sealer: SinkSealer, sink: AlertSink, secrets: dict[str, str]) -> dict[str, SealedSecret]:
    """Seal each secret for the sink.

    Args:
        sealer: The sealer.
        sink: The sink, naming its org, id and type.
        secrets: The plaintext secrets, by field.

    Returns:
        The sealed secrets, by field.

    Raises:
        HTTPException: 503 when no master key is available.
    """
    try:
        return {
            name: sealer.seal(sink.type, org_id=sink.org_id, sink_id=sink.sink_id, field=name, value=value)
            for name, value in secrets.items()
        }
    except MasterKeyUnavailable:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, SECRETS_UNAVAILABLE, "Secrets cannot be sealed right now."
        ) from None


def _opened(sealer: SinkSealer, stored: StoredSink) -> dict[str, str]:
    """Open a stored sink's secrets, for an update that keeps some of them.

    Args:
        sealer: The sealer.
        stored: The stored sink.

    Returns:
        Each opened secret, by field.

    Raises:
        HTTPException: 503 when no master key is available.
    """
    sink = stored.sink
    try:
        return {
            name: sealer.open(sink.type, org_id=sink.org_id, sink_id=sink.sink_id, field=name, sealed=sealed)
            for name, sealed in stored.sealed.items()
        }
    except MasterKeyUnavailable:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, SECRETS_UNAVAILABLE, "Secrets cannot be opened right now."
        ) from None


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_sink(  # noqa: PLR0913
    body: SinkCreate, *, org_id: OrgId, repository: Repo, sealer: Sealer, registry: Registry, resolver: ResolverDep
) -> AlertSink:
    """Add an alert sink to the caller's org.

    Args:
        body: The sink to add, secrets included.
        org_id: The caller's org.
        repository: The sink repository.
        sealer: Seals the sink's secrets.
        registry: The sink types.
        resolver: Resolves hostnames for the SSRF guard.

    Returns:
        The sink, without its secrets.

    Raises:
        HTTPException: 422 for an unavailable type, an invalid configuration or a refused
            target, 409 past the per-org limit, 503 when secrets cannot be sealed.
    """
    plugin = _plugin(registry, body.type)
    config = await _prepared(plugin, body.config, {}, resolver)
    now = now_iso()
    secrets = config.secret_values()
    sink = AlertSink(
        sink_id=new_ulid(),
        org_id=org_id,
        name=body.name,
        type=body.type,
        enabled=body.enabled,
        config=config.public(),
        secrets_set=tuple(sorted(secrets)),
        version=1,
        created_at=now,
        updated_at=now,
    )
    try:
        repository.create(StoredSink(sink=sink, sealed=_seal(sealer, sink, secrets)))
    except SinkLimitExceededError:
        raise _error(status.HTTP_409_CONFLICT, SINK_LIMIT, "The org has the most alert sinks it may.") from None
    except SinkConflictError:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The alert sink already exists.") from None
    return sink


@router.get("")
def list_sinks(org_id: OrgId, repository: Repo) -> AlertSinkList:
    """List the caller's alert sinks, oldest first.

    Args:
        org_id: The caller's org.
        repository: The sink repository.

    Returns:
        The sinks, without their secrets.
    """
    return AlertSinkList(items=[stored.sink for stored in repository.all_for(org_id)])


@router.get("/{sink_id}")
def get_sink(sink_id: str, org_id: OrgId, repository: Repo) -> AlertSink:
    """Read one of the caller's alert sinks.

    Args:
        sink_id: The sink.
        org_id: The caller's org.
        repository: The sink repository.

    Returns:
        The sink, without its secrets.
    """
    return _found(repository, org_id, sink_id).sink


@router.patch("/{sink_id}")
async def update_sink(  # noqa: PLR0913
    sink_id: str,
    body: SinkUpdate,
    *,
    org_id: OrgId,
    repository: Repo,
    sealer: Sealer,
    registry: Registry,
    resolver: ResolverDep,
) -> AlertSink:
    """Change one of the caller's alert sinks.

    Args:
        sink_id: The sink.
        body: The change; a secret the new configuration leaves out keeps its value.
        org_id: The caller's org.
        repository: The sink repository.
        sealer: Seals and opens the sink's secrets.
        registry: The sink types.
        resolver: Resolves hostnames for the SSRF guard.

    Returns:
        The sink as changed, without its secrets.

    Raises:
        HTTPException: 404 for an unknown sink, 409 when it changed since `version`, 422 for
            an invalid configuration or a refused target, 503 when secrets are unavailable.
    """
    stored = _found(repository, org_id, sink_id)
    current = stored.sink
    if current.version != body.version:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The alert sink changed since it was read.")
    config_public = current.config
    sealed = stored.sealed
    if body.config is not None:
        plugin = _plugin(registry, current.type)
        config = await _prepared(plugin, body.config, _opened(sealer, stored), resolver)
        config_public = config.public()
        sealed = _seal(sealer, current, config.secret_values())
    enabled = current.enabled if body.enabled is None else body.enabled
    changed = current.model_copy(
        update={
            "name": body.name if body.name is not None else current.name,
            "enabled": enabled,
            "config": config_public,
            "secrets_set": tuple(sorted(sealed)),
            "disabled_reason": None if body.enabled else current.disabled_reason,
            "version": current.version + 1,
            "updated_at": now_iso(),
        }
    )
    try:
        repository.replace(StoredSink(sink=changed, sealed=sealed), expected_version=body.version)
    except SinkConflictError:
        raise _error(status.HTTP_409_CONFLICT, VERSION_CONFLICT, "The alert sink changed since it was read.") from None
    return changed


@router.delete("/{sink_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_sink(sink_id: str, org_id: OrgId, repository: Repo) -> Response:
    """Delete one of the caller's alert sinks.

    Args:
        sink_id: The sink.
        org_id: The caller's org.
        repository: The sink repository.

    Returns:
        An empty 204.

    Raises:
        HTTPException: 404 for an unknown sink.
    """
    if not repository.remove(org_id, sink_id):
        raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "Alert sink not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@deliveries_router.get("/{incident_id}/deliveries")
def list_deliveries(incident_id: str, org_id: OrgId, repository: Repo) -> DeliveryRecordList:
    """List how each sink delivery of one of the caller's incidents ended.

    Args:
        incident_id: The incident.
        org_id: The caller's org.
        repository: The sink repository.

    Returns:
        One record per sink and change kind attempted; empty for an incident never
        delivered or not the caller's.
    """
    return DeliveryRecordList(items=repository.deliveries(org_id, incident_id))
