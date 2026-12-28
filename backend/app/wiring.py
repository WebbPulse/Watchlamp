"""Watchlamp's domain registry and the builder every composition root goes through.

The descriptor, the builder and the entrypoint pair come from `webbpulse.composition`.
What stays here is the registry and the middleware Watchlamp adds to every app.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Final

from webbpulse import composition
from webbpulse.http import TrailingSlashMiddleware

from app.settings import Settings, get_settings
from app.unsubscribe_redaction import redact_unsubscribe_queries
from app.version import VERSION

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fastapi import APIRouter, FastAPI

SERVICE_NAME_TEMPLATE: Final = "watchlamp-{domain}"
"""Service name pattern, matching the `SERVICE_NAME` Terraform sets on the function."""

READINESS_PATH: Final = "/ping"
"""The Lambda Web Adapter's readiness probe, answered by the shell with no domain or AWS call."""


ACTIVE_TABLE_STATUS: Final = "ACTIVE"
"""The DescribeTable status `/ready` requires of the main table."""

E2E_TARGET_ENVIRONMENT: Final = "staging"
"""The one environment that serves the switchable e2e target."""


def table_ready(settings: Settings) -> bool:
    """Describe the main table and report whether it is active, the `/ready` probe.

    The repository is imported here so the readiness probe and `/health` load no DynamoDB
    client during init. A DescribeTable failure propagates, and the shared router reads it as
    not ready.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        True when the table describes as active, otherwise False.
    """
    from app.db import repository  # noqa: PLC0415

    return repository(settings).table.table_status == ACTIVE_TABLE_STATUS


def _monitors_routers() -> Sequence[APIRouter]:
    """Import and return the monitors domain's routers.

    Returns:
        The monitors domain's routers.
    """
    from app.domains.monitors.router import router  # noqa: PLC0415

    return [router]


def _incidents_routers() -> Sequence[APIRouter]:
    """Import and return the incidents and maintenance domains' routers.

    Returns:
        The incidents and maintenance routers.
    """
    from app.domains.incidents.router import router as incidents  # noqa: PLC0415
    from app.domains.maintenance.router import router as maintenance  # noqa: PLC0415

    return [incidents, maintenance]


def _identity_routers(settings: Settings) -> Sequence[APIRouter]:
    """Import and build the identity domain's issuer router, which declares its own paths.

    Args:
        settings: The resolved application settings.

    Returns:
        The identity domain's routers.
    """
    from app.domains.identity.router import build_routers  # noqa: PLC0415

    return build_routers(settings)


def _statuspages_routers() -> Sequence[APIRouter]:
    """Import and return the status pages domain's routers.

    Returns:
        The status pages domain's routers.
    """
    from app.domains.statuspages.router import router  # noqa: PLC0415

    return [router]


def _orgs_routers() -> Sequence[APIRouter]:
    """Import and return the org membership domain's routers.

    Returns:
        The org membership domain's routers.
    """
    from app.domains.orgs.router import router  # noqa: PLC0415

    return [router]


def _apikeys_routers(settings: Settings) -> Sequence[APIRouter]:
    """Import and build the API key domain's router, which declares its own paths.

    Args:
        settings: The resolved application settings.

    Returns:
        The API key domain's routers.
    """
    from app.domains.apikeys.router import build_routers  # noqa: PLC0415

    return build_routers(settings)


def _alerts_routers() -> Sequence[APIRouter]:
    """Import and return the alert sinks domain's routers.

    Returns:
        The alert sink, delivery record, email confirmation, unsubscribe and Linear install routers.
    """
    from app.domains.alerts.linear_router import router as linear_router  # noqa: PLC0415
    from app.domains.alerts.router import confirmations_router, deliveries_router, router  # noqa: PLC0415
    from app.domains.alerts.unsubscribe_router import router as unsubscribe_router  # noqa: PLC0415

    return [router, deliveries_router, confirmations_router, unsubscribe_router, linear_router]


def _e2e_target_routers(settings: Settings) -> Sequence[APIRouter]:
    """Import and return the switchable e2e target's router on staging, and nothing anywhere else.

    Args:
        settings: The resolved application settings.

    Returns:
        The e2e target's router on staging, otherwise no router, so its paths answer 404.
    """
    if settings.environment != E2E_TARGET_ENVIRONMENT:
        return []
    from app.domains.e2e_target.router import router  # noqa: PLC0415

    return [router]


DOMAINS: Final = composition.DomainRegistry(
    [
        composition.Domain(
            name="monitors",
            title="Watchlamp monitors",
            load_routers=_monitors_routers,
            service_name_template=SERVICE_NAME_TEMPLATE,
            repositories=("main",),
        ),
        composition.Domain(
            name="incidents",
            title="Watchlamp incidents and maintenance",
            load_routers=_incidents_routers,
            service_name_template=SERVICE_NAME_TEMPLATE,
            repositories=("main",),
        ),
        composition.Domain(
            name="statuspages",
            title="Watchlamp status pages",
            load_routers=_statuspages_routers,
            service_name_template=SERVICE_NAME_TEMPLATE,
            repositories=("main",),
        ),
        composition.Domain(
            name="alerts",
            title="Watchlamp alert sinks",
            load_routers=_alerts_routers,
            service_name_template=SERVICE_NAME_TEMPLATE,
            repositories=("main",),
        ),
        composition.Domain(
            name="orgs",
            title="Watchlamp org membership",
            load_routers=_orgs_routers,
            service_name_template=SERVICE_NAME_TEMPLATE,
            repositories=("main",),
        ),
        composition.Domain(
            name="apikeys",
            title="Watchlamp API keys",
            load_unprefixed_routers=_apikeys_routers,
            service_name_template=SERVICE_NAME_TEMPLATE,
        ),
        composition.Domain(
            name="identity",
            title="Watchlamp identity",
            load_unprefixed_routers=_identity_routers,
            service_name_template=SERVICE_NAME_TEMPLATE,
        ),
        composition.Domain(
            name="e2e-target",
            title="Watchlamp staging e2e target",
            load_unprefixed_routers=_e2e_target_routers,
            service_name_template=SERVICE_NAME_TEMPLATE,
            repositories=("main",),
        ),
    ]
)


def _ping() -> dict[str, str]:
    """Answer the readiness probe without touching a domain or a dependency.

    Returns:
        A fixed body naming the process as up.
    """
    return {"status": "ok"}


def _add_readiness_route(app: FastAPI, domains: Sequence[composition.Domain]) -> None:
    """Add the readiness probe the Lambda Web Adapter polls until init completes.

    `/ready` describes the main table, so probing it would hold every cold start on a
    DynamoDB client and a network round trip. The probe is kept out of the OpenAPI
    document because the gateway does not route it.

    Args:
        app: The application being built.
        domains: The domains it serves, unused.
    """
    _ = domains
    app.add_api_route(READINESS_PATH, _ping, methods=["GET"], include_in_schema=False)


def _add_routing_middleware(app: FastAPI, domains: Sequence[composition.Domain]) -> None:
    """Add trailing slash handling, the outermost middleware, once every router is in.

    Args:
        app: The application being built.
        domains: The domains it serves, unused.
    """
    _ = domains
    app.add_middleware(TrailingSlashMiddleware, router=app.router)


def build_app(
    domains: Sequence[composition.Domain] | None = None,
    *,
    settings: Settings | None = None,
    title: str = "Watchlamp API",
) -> FastAPI:
    """Build one application serving the given domains, every domain by default.

    Args:
        domains: The domains to serve, or None for every registered domain.
        settings: The settings to build with, or None for the process-wide settings.
        title: The OpenAPI title.

    Returns:
        The built FastAPI application.
    """
    resolved = settings if settings is not None else get_settings()
    app = composition.build_domain_app(
        list(domains) if domains is not None else list(DOMAINS.values()),
        registry=DOMAINS,
        settings=resolved,
        title=title,
        service_name="watchlamp-api",
        after_routers=[_add_readiness_route, _add_routing_middleware],
        instrument=True,
        version=VERSION,
        redirect_slashes=False,
        error_envelope="detailed",
        readiness=partial(table_ready, resolved),
        include_root=True,
    )
    redact_unsubscribe_queries(app)
    return app
