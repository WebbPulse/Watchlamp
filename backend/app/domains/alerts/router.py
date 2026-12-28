"""The alert sinks router: tenant-scoped CRUD at `/v1/alert-sinks`, and delivery records.

The org every route acts in is the one the verified credential is bound to, so no request
can reach another org's sinks. A sink's secrets are sealed on create and update, bound to
the org, the sink and the field, and no response ever carries one: a read names which are
set. A webhook URL is vetted by the SSRF guard, DNS included, before it is saved.

Saving an enabled email sink mails a confirmation link to each recipient that has not
confirmed yet. The link opens a public page whose button confirms, so a mail scanner that
fetches links cannot confirm on the recipient's behalf. The page posts the token in the
body, never a path or query, because access logs and traces record those. An email sink's
read says which of its recipients confirmed, and asking for a confirmation again names the
recipient in the body for the same reason.
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, SecretStr, ValidationError
from webbpulse.dynamodb import new_ulid, now_iso
from webbpulse.identity.crypto import MasterKeyUnavailable, SealedSecret

from app.domains.alerts.confirmation_page import PAGE, PAGE_HEADERS
from app.domains.alerts.delivery_setup import opened_config, sink_dependencies
from app.domains.alerts.email_confirmations import (
    ConfirmationMailer,
    EmailRecipientRepository,
    RecipientRecord,
    ResendOutcome,
    ResendRefusal,
    daily_email_cap,
    email_recipient_repository,
    hash_secret,
    parse_token,
)
from app.domains.alerts.email_unsubscribes import EmailUnsubscribeRepository, email_unsubscribe_repository
from app.domains.alerts.records import (
    AlertSink,
    DeliveryRecord,
    EmailAlertSink,
    RecipientResend,
    RecipientState,
    SinkConfigBody,
    SinkCreate,
    SinkType,
    SinkUpdate,
    StoredSink,
)
from app.domains.alerts.registry import (
    PermanentDeliveryError,
    SinkConfig,
    SinkDependencies,
    SinkPlugin,
    SinkRegistry,
    default_registry,
)
from app.domains.alerts.repository import (
    AlertSinkRepository,
    SinkConflictError,
    SinkLimitExceededError,
    alert_sink_repository,
)
from app.domains.alerts.resubscribe_mail import ResubscribeMailer
from app.domains.alerts.sealing import SinkSealer, sink_sealer
from app.domains.alerts.ses import SesEmailSender
from app.domains.alerts.sink_test import SinkTestQuota, SinkTestResult, send_test_alert, sink_test_quota
from app.domains.alerts.sinks.email import EmailSinkConfig, validate_address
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
RECIPIENT_CONFIRMED: Final = "RECIPIENT_ALREADY_CONFIRMED"
RECIPIENT_COMPLAINED: Final = "RECIPIENT_COMPLAINED"
RECIPIENT_UNSUBSCRIBED: Final = "RECIPIENT_UNSUBSCRIBED"
RESEND_COOLDOWN_ACTIVE: Final = "RESEND_COOLDOWN"
EMAIL_CAP_REACHED: Final = "EMAIL_CAP_REACHED"
EMAIL_SEND_FAILED: Final = "EMAIL_SEND_FAILED"
EMAIL_UNAVAILABLE: Final = "EMAIL_UNAVAILABLE"
INVALID_LINK: Final = "INVALID_LINK"
SINK_DISABLED: Final = "SINK_DISABLED"
TEST_LIMIT: Final = "TEST_ALERT_LIMIT"
_TEST_LIMIT_MESSAGES: Final[dict[Literal["sink", "org"], str]] = {
    "sink": "This alert sink was tested too often. Try again later.",
    "org": "Your organization sent too many test alerts. Try again later.",
}
MAX_TOKEN_LENGTH: Final = 1024
INVALID_LINK_RESPONSES: Final[dict[int | str, dict[str, object]]] = {
    status.HTTP_400_BAD_REQUEST: {
        "description": "The link is malformed, unknown, used or expired.",
    },
}

_log: Final = logging.getLogger(__name__)


class AlertSinkList(BaseModel):
    """Every sink in the caller's org."""

    items: list[EmailAlertSink | AlertSink]


class DeliveryRecordList(BaseModel):
    """Every delivery record of one incident."""

    items: list[DeliveryRecord]


class ConfirmationRequest(BaseModel):
    """The token a confirmation page read from its URL fragment."""

    token: SecretStr


class ConfirmedRecipient(BaseModel):
    """An address that now receives Watchlamp alert email."""

    address: str


router = APIRouter(prefix="/v1/alert-sinks", tags=["alert-sinks"])
deliveries_router = APIRouter(prefix="/v1/incidents", tags=["alert-sinks"])
confirmations_router = APIRouter(prefix="/v1/email-confirmations", tags=["alert-sinks"])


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


def get_recipients() -> EmailRecipientRepository:
    """Return the email confirmation repository for the process settings.

    Returns:
        The repository.
    """
    return email_recipient_repository(get_settings())


def get_unsubscribes() -> EmailUnsubscribeRepository:
    """Return the email unsubscribe repository for the process settings.

    Returns:
        The repository.
    """
    return email_unsubscribe_repository(get_settings())


def get_mailer() -> ConfirmationMailer:
    """Return the confirmation mailer for the process settings, sending through SES.

    Returns:
        The mailer.
    """
    settings = get_settings()
    recipients = email_recipient_repository(settings)
    return ConfirmationMailer(
        repository=recipients,
        sender=SesEmailSender(configuration_set=settings.alert_email_configuration_set, single_attempt=True),
        from_address=settings.alert_email_from,
        api_url=settings.api_url,
        cap=daily_email_cap(settings, recipients),
    )


def get_resubscribe_mailer() -> ResubscribeMailer:
    """Return the resubscribe mailer for the process settings, sending through SES.

    Returns:
        The mailer.
    """
    settings = get_settings()
    recipients = email_recipient_repository(settings)
    return ResubscribeMailer(
        unsubscribes=email_unsubscribe_repository(settings),
        recipients=recipients,
        sender=SesEmailSender(configuration_set=settings.alert_email_configuration_set, single_attempt=True),
        from_address=settings.alert_email_from,
        api_url=settings.api_url,
        cap=daily_email_cap(settings, recipients),
    )


def get_test_quota() -> SinkTestQuota:
    """Return the test alert quota for the process settings.

    Returns:
        The quota.
    """
    return sink_test_quota(get_settings())


def get_sink_dependencies() -> SinkDependencies:
    """Return what a test alert's sink draws on, the seam tests stub the network through.

    Returns:
        The dependencies, whose email sender mails at most once per call.
    """
    return sink_dependencies(get_settings(), get_repository(), get_sealer(), single_attempt=True)


OrgId = Annotated[str, Depends(current_org)]
Repo = Annotated[AlertSinkRepository, Depends(get_repository)]
Sealer = Annotated[SinkSealer, Depends(get_sealer)]
Registry = Annotated[SinkRegistry, Depends(get_registry)]
ResolverDep = Annotated[Resolver, Depends(get_resolver)]
Mailer = Annotated[ConfirmationMailer, Depends(get_mailer)]
Recipients = Annotated[EmailRecipientRepository, Depends(get_recipients)]
Unsubscribes = Annotated[EmailUnsubscribeRepository, Depends(get_unsubscribes)]
ResubscribeMail = Annotated[ResubscribeMailer, Depends(get_resubscribe_mailer)]
TestQuota = Annotated[SinkTestQuota, Depends(get_test_quota)]
Dependencies = Annotated[SinkDependencies, Depends(get_sink_dependencies)]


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


def _recipient_state(address: str, record: RecipientRecord | None, *, unsubscribed: bool) -> RecipientState:
    """Describe one recipient of one email sink.

    Args:
        address: The recipient.
        record: Its confirmation record in the org, None when it was never mailed.
        unsubscribed: Whether it unsubscribed from the org's alert email, which outranks its confirmation.

    Returns:
        The state, saying why the recipient was unconfirmed only while it is pending.
    """
    if record is None:
        return RecipientState(address=address, status="unsubscribed" if unsubscribed else "pending")
    shown = "unsubscribed" if unsubscribed else record.status
    pending = shown == "pending"
    return RecipientState(
        address=address,
        status=shown,
        last_sent_at=record.last_sent_at,
        unconfirmed_reason=record.unconfirmed_reason if pending else None,
        unconfirmed_at=record.unconfirmed_at if pending else None,
    )


def _presented(
    recipients: EmailRecipientRepository, unsubscribes: EmailUnsubscribeRepository, org_id: str, sinks: list[AlertSink]
) -> list[AlertSink]:
    """Add each email sink's recipient states to it, leaving other types alone.

    Args:
        recipients: The confirmation repository.
        unsubscribes: The unsubscribe repository.
        org_id: The org that owns the sinks.
        sinks: The stored sinks.

    Returns:
        The sinks as reads return them, in the same order.
    """
    addresses = {
        sink.sink_id: EmailSinkConfig.model_validate(sink.config).recipients for sink in sinks if sink.type == "email"
    }
    records = recipients.records_for(org_id, [address for named in addresses.values() for address in named])
    left = unsubscribes.unsubscribed(org_id) if addresses else frozenset[str]()
    return [
        EmailAlertSink(
            **sink.model_dump(),
            recipient_status=tuple(
                _recipient_state(address, records.get(address), unsubscribed=address.lower() in left)
                for address in addresses[sink.sink_id]
            ),
        )
        if sink.sink_id in addresses
        else sink
        for sink in sinks
    ]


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
    missing = config.missing_secrets()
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


def _confirm_subscribed(mailer: ConfirmationMailer, unsubscribes: EmailUnsubscribeRepository, sink: AlertSink) -> None:
    """Mail confirmation links to an email sink's unconfirmed recipients, except any that unsubscribed.

    Args:
        mailer: Mails the links.
        unsubscribes: The unsubscribe repository.
        sink: The saved sink.
    """
    left = unsubscribes.unsubscribed(sink.org_id)
    recipients = EmailSinkConfig.model_validate(sink.config).recipients
    mailer.request(sink.org_id, [address for address in recipients if address.lower() not in left])


async def _request_confirmations(
    mailer: ConfirmationMailer, unsubscribes: EmailUnsubscribeRepository, sink: AlertSink
) -> None:
    """Mail confirmation links for an enabled email sink's unconfirmed recipients, best effort.

    The sink is already saved, so a failure here is logged and never fails the request.

    Args:
        mailer: Mails the links.
        unsubscribes: The unsubscribe repository.
        sink: The saved sink.
    """
    if sink.type != "email" or not sink.enabled:
        return
    try:
        await asyncio.to_thread(_confirm_subscribed, mailer, unsubscribes, sink)
    except Exception as error:  # noqa: BLE001
        _log.warning(
            "email confirmation request failed",
            extra={"org_id": sink.org_id, "sink_id": sink.sink_id, "error": type(error).__name__},
        )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_sink(  # noqa: PLR0913
    body: SinkCreate,
    *,
    org_id: OrgId,
    repository: Repo,
    sealer: Sealer,
    registry: Registry,
    resolver: ResolverDep,
    mailer: Mailer,
    recipients: Recipients,
    unsubscribes: Unsubscribes,
) -> EmailAlertSink | AlertSink:
    """Add an alert sink to the caller's org, mailing an email sink's confirmation links.

    Args:
        body: The sink to add, secrets included.
        org_id: The caller's org.
        repository: The sink repository.
        sealer: Seals the sink's secrets.
        registry: The sink types.
        resolver: Resolves hostnames for the SSRF guard.
        mailer: Mails confirmation links to an email sink's unconfirmed recipients.
        recipients: The confirmation repository.
        unsubscribes: The unsubscribe repository.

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
    await _request_confirmations(mailer, unsubscribes, sink)
    return _presented(recipients, unsubscribes, org_id, [sink])[0]


@router.get("")
def list_sinks(org_id: OrgId, repository: Repo, recipients: Recipients, unsubscribes: Unsubscribes) -> AlertSinkList:
    """List the caller's alert sinks, oldest first.

    Args:
        org_id: The caller's org.
        repository: The sink repository.
        recipients: The confirmation repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The sinks, without their secrets.
    """
    sinks = [stored.sink for stored in repository.all_for(org_id)]
    return AlertSinkList(items=[*_presented(recipients, unsubscribes, org_id, sinks)])


@router.get("/{sink_id}")
def get_sink(
    sink_id: str, org_id: OrgId, repository: Repo, recipients: Recipients, unsubscribes: Unsubscribes
) -> EmailAlertSink | AlertSink:
    """Read one of the caller's alert sinks.

    Args:
        sink_id: The sink.
        org_id: The caller's org.
        repository: The sink repository.
        recipients: The confirmation repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The sink, without its secrets.
    """
    return _presented(recipients, unsubscribes, org_id, [_found(repository, org_id, sink_id).sink])[0]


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
    mailer: Mailer,
    recipients: Recipients,
    unsubscribes: Unsubscribes,
) -> EmailAlertSink | AlertSink:
    """Change one of the caller's alert sinks, mailing an email sink's confirmation links.

    Args:
        sink_id: The sink.
        body: The change; a secret the new configuration leaves out keeps its value.
        org_id: The caller's org.
        repository: The sink repository.
        sealer: Seals and opens the sink's secrets.
        registry: The sink types.
        resolver: Resolves hostnames for the SSRF guard.
        mailer: Mails confirmation links to an email sink's unconfirmed recipients.
        recipients: The confirmation repository.
        unsubscribes: The unsubscribe repository.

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
    await _request_confirmations(mailer, unsubscribes, changed)
    return _presented(recipients, unsubscribes, org_id, [changed])[0]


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


def _named_recipient(sink: AlertSink, given: str) -> str:
    """Find the recipient of an email sink a caller named.

    Args:
        sink: The sink.
        given: The address as given.

    Returns:
        The address as the sink's configuration names it.

    Raises:
        HTTPException: 404 when the sink is not an email sink or does not name the address.
    """
    if sink.type == "email":
        try:
            address = validate_address(given)
        except ValueError:
            address = None
        if address in EmailSinkConfig.model_validate(sink.config).recipients:
            return address
    raise _error(status.HTTP_404_NOT_FOUND, NOT_FOUND, "The alert sink has no such email recipient.")


_RESEND_REFUSALS: Final[dict[ResendRefusal, tuple[int, str, str]]] = {
    "confirmed": (status.HTTP_409_CONFLICT, RECIPIENT_CONFIRMED, "The recipient already confirmed."),
    "complained": (
        status.HTTP_409_CONFLICT,
        RECIPIENT_COMPLAINED,
        "The recipient reported Watchlamp email as spam, so no confirmation can be sent to them.",
    ),
    "cooldown": (
        status.HTTP_429_TOO_MANY_REQUESTS,
        RESEND_COOLDOWN_ACTIVE,
        "A confirmation email was sent to this recipient recently.",
    ),
    "capped": (status.HTTP_429_TOO_MANY_REQUESTS, EMAIL_CAP_REACHED, "The org's daily email allowance is spent."),
    "failed": (status.HTTP_502_BAD_GATEWAY, EMAIL_SEND_FAILED, "The confirmation email could not be sent."),
    "unconfigured": (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        EMAIL_UNAVAILABLE,
        "Email is not available right now.",
    ),
}


def _resend_refusal(outcome: ResendOutcome) -> HTTPException | None:
    """Turn a confirmation that was not sent into its refusal.

    Args:
        outcome: How the resend ended.

    Returns:
        The exception to raise, or None when the email was sent.
    """
    if outcome.status == "sent":
        return None
    refusal = _error(*_RESEND_REFUSALS[outcome.status])
    if outcome.status == "cooldown":
        refusal.headers = {"Retry-After": str(outcome.retry_after)}
    return refusal


@router.post("/{sink_id}/recipients/resend", status_code=status.HTTP_202_ACCEPTED)
def resend_confirmation(  # noqa: PLR0913
    sink_id: str,
    body: RecipientResend,
    *,
    org_id: OrgId,
    repository: Repo,
    mailer: Mailer,
    recipients: Recipients,
    unsubscribes: Unsubscribes,
) -> RecipientState:
    """Mail one recipient of the caller's email sink its confirmation link again.

    Limited to one email per recipient and cooldown across the org, and by the org's daily
    email allowance.

    Args:
        sink_id: The sink.
        body: The recipient.
        org_id: The caller's org.
        repository: The sink repository.
        mailer: Mails the link.
        recipients: The confirmation repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The recipient's confirmation state after the send.

    Raises:
        HTTPException: 404 for an unknown sink or recipient, 409 when the recipient already
            confirmed, reported the email as spam or unsubscribed from the org, 429 within the
            cooldown or past the daily allowance, 502 when the provider refuses the email, 503
            when email is not configured.
    """
    address = _named_recipient(_found(repository, org_id, sink_id).sink, body.address)
    if address.lower() in unsubscribes.unsubscribed(org_id):
        raise _error(
            status.HTTP_409_CONFLICT, RECIPIENT_UNSUBSCRIBED, "The recipient unsubscribed from your alert email."
        )
    refusal = _resend_refusal(mailer.resend(org_id, address))
    if refusal is not None:
        raise refusal
    return _recipient_state(address, recipients.find(org_id, address), unsubscribed=False)


@router.post("/{sink_id}/test")
async def test_sink(  # noqa: PLR0913
    sink_id: str,
    *,
    org_id: OrgId,
    repository: Repo,
    sealer: Sealer,
    registry: Registry,
    quota: TestQuota,
    dependencies: Dependencies,
) -> SinkTestResult:
    """Send one clearly labelled test alert through one of the caller's alert sinks.

    The answer waits for the channel. No incident is opened, no other channel is used, and a
    failure never disables the sink. An email sink mails only its confirmed recipients, within
    the org's daily email allowance.

    Args:
        sink_id: The sink.
        org_id: The caller's org.
        repository: The sink repository.
        sealer: Opens the sink's secrets.
        registry: The sink types.
        quota: Counts the sink's and the org's tests per hour.
        dependencies: What the sink draws on.

    Returns:
        Whether the channel accepted the test, and why not.

    Raises:
        HTTPException: 404 for an unknown sink, 409 for a disabled one, 422 for an unavailable
            type, 429 past the sink's or the org's hourly limit, 503 when its secrets are unavailable.
    """
    stored = _found(repository, org_id, sink_id)
    if not stored.sink.enabled:
        raise _error(status.HTTP_409_CONFLICT, SINK_DISABLED, "The alert sink is disabled. Enable it to test it.")
    plugin = _plugin(registry, stored.sink.type)
    refused = quota.take(org_id, sink_id, datetime.now(UTC))
    if refused is not None:
        refusal = _error(status.HTTP_429_TOO_MANY_REQUESTS, TEST_LIMIT, _TEST_LIMIT_MESSAGES[refused.scope])
        refusal.headers = {"Retry-After": str(refused.retry_after_s)}
        raise refusal
    try:
        config = opened_config(plugin, stored, sealer)
    except MasterKeyUnavailable:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, SECRETS_UNAVAILABLE, "Secrets cannot be opened right now."
        ) from None
    except PermanentDeliveryError as error:
        return SinkTestResult(status="failed", detail=error.detail)
    result = await send_test_alert(plugin, dependencies, stored.sink, config)
    _log.info(
        "test alert",
        extra={
            "org_id": org_id,
            "sink_id": sink_id,
            "sink_type": stored.sink.type,
            "status": result.status,
            "detail": result.detail,
        },
    )
    return result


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


@confirmations_router.get("", response_class=HTMLResponse)
def confirmation_page() -> HTMLResponse:
    """Serve the page a confirmation link opens, which holds the token in its URL fragment.

    Opening it changes nothing, so a mail scanner that fetches the link confirms nothing.

    Returns:
        The page, the same for every link.
    """
    return HTMLResponse(PAGE, headers=PAGE_HEADERS)


@confirmations_router.post("", responses=INVALID_LINK_RESPONSES)
def confirm_recipient(body: ConfirmationRequest, recipients: Recipients) -> ConfirmedRecipient:
    """Confirm that an address wants Watchlamp alert email, once per link.

    Args:
        body: The token from the confirmation link.
        recipients: The confirmation repository.

    Returns:
        The confirmed address.

    Raises:
        HTTPException: 400 for a malformed, unknown, used or expired link.
    """
    token = body.token.get_secret_value()
    claim = parse_token(token) if len(token) <= MAX_TOKEN_LENGTH else None
    if claim is None or not recipients.confirm(
        claim.org_id, claim.address, token_hash=hash_secret(claim.secret), now=datetime.now(UTC)
    ):
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_LINK, "The link is not valid. It may have expired.")
    return ConfirmedRecipient(address=claim.address)
