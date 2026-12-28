"""Mounts the `webbpulse.identity` issuer router under `/api/auth`.

It serves discovery, JWKS, password sign-in, email verification and password reset.

The router declares the issuer's own paths, so it mounts unprefixed. Deployed functions
read every `IDENTITY_*` value Terraform sets and sign in KMS. A workstation or test run
with no `IDENTITY_ISSUER` gets a local issuer signing in process, so the app and its
OpenAPI document build with no AWS at all.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final

from webbpulse.config import DEPLOYED_ENVIRONMENTS
from webbpulse.identity import IdentitySettings, build_dynamo_router
from webbpulse.identity.router import EMAIL_CHANGE_CONFIRM_PATH, EMAIL_CHANGE_PATH

from app.domains.identity.hooks import WatchlampIdentityHooks
from app.domains.identity.mail import identity_email_sender
from app.domains.identity.users import WatchlampUser
from app.version import VERSION

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fastapi import APIRouter
    from starlette.routing import BaseRoute

    from app.settings import Settings

IDENTITY_SERVICE_NAME: Final = "watchlamp-identity"
"""The service name the identity routes report to logs and traces."""

ISSUER_ENV: Final = "IDENTITY_ISSUER"
"""The variable whose absence selects the local issuer outside a deployed environment."""

LOCAL_ISSUER: Final = "http://localhost:8013/api/auth"
"""The issuer a local run serves, on the port `app.lambda_api` listens on locally."""

LOCAL_AUDIENCE: Final = "watchlamp-local-api"
"""The audience a local run stamps, following the `watchlamp-<env>-api` convention."""

LOCAL_SIGNING_KEY_ARN: Final = "arn:aws:kms:us-west-2:000000000000:key/watchlamp-local"
"""A placeholder key id for the in-process signer, which never calls KMS."""

UNSERVED_PATHS: Final = (EMAIL_CHANGE_PATH, EMAIL_CHANGE_CONFIRM_PATH)
"""Email routes the package mounts with the rest that no screen uses, so none is served."""


def build_identity_settings(settings: Settings) -> IdentitySettings:
    """Build the issuer's settings for this deployment.

    Sign-up, passkeys, TOTP and social sign-in stay off until the features that need
    them land. Only password sign-in, email verification, password reset and the e2e user
    routes can mount, and registration answers that it is closed.

    Args:
        settings: The application settings naming the environment.

    Returns:
        The identity settings, from `IDENTITY_*` when deployed or configured, otherwise
        the local issuer.
    """
    local = settings.environment not in DEPLOYED_ENVIRONMENTS and not os.environ.get(ISSUER_ENV, "").strip()
    if local:
        return IdentitySettings(
            environment=settings.environment,
            issuer=LOCAL_ISSUER,
            audience=LOCAL_AUDIENCE,
            signer="local",
            signing_key_arns=[LOCAL_SIGNING_KEY_ARN],
            registration_enabled=False,
            passkeys_enabled=False,
            totp_enabled=False,
            oauth_providers=[],
        )
    return IdentitySettings(  # pyright: ignore[reportCallIssue]
        registration_enabled=False,
        passkeys_enabled=False,
        totp_enabled=False,
        oauth_providers=[],
    )


def _is_served(route: BaseRoute) -> bool:
    """Tell whether Watchlamp serves a route the identity package mounted.

    Args:
        route: The route.

    Returns:
        False for the sign-in address change routes.
    """
    path: str = getattr(route, "path", "")
    return not path.endswith(UNSERVED_PATHS)


def build_routers(settings: Settings) -> Sequence[APIRouter]:
    """Build the issuer router over this deployment's identity and users tables.

    Args:
        settings: The application settings naming the table prefix and endpoint.

    Returns:
        The identity router, to mount with no prefix of its own.
    """
    prefix = settings.dynamodb_table_prefix
    endpoint_url = settings.dynamodb_endpoint_url
    hooks = WatchlampIdentityHooks(model=WatchlampUser, prefix=prefix, endpoint_url=endpoint_url)
    identity_settings = build_identity_settings(settings)
    router = build_dynamo_router(
        identity_settings,
        hooks,
        prefix=prefix,
        endpoint_url=endpoint_url,
        service=IDENTITY_SERVICE_NAME,
        version=VERSION,
        email_sender=identity_email_sender(identity_settings, settings),
    )
    router.routes[:] = [route for route in router.routes if _is_served(route)]
    return [router]
