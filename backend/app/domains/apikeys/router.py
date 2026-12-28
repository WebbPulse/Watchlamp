"""The API key routes: the shared management router, bound to the signed-in owner's org."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, status
from starlette.concurrency import run_in_threadpool
from webbpulse.identity.api_key_routes import DEFAULT_MANAGE_PERMISSION, ApiKeyEvent, ApiKeyPrincipal
from webbpulse.identity.api_key_routes import router as api_key_router

from app.domains.apikeys.scopes import ROLE_SCOPES, SCOPES, current_membership
from app.domains.apikeys.store import api_key_store
from app.settings import get_settings
from app.tenancy import Person, current_person

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.settings import Settings

MAX_LIVE_KEYS: Final = 50
"""The most usable keys an org may hold."""

TOO_MANY_KEYS: Final = "TOO_MANY_KEYS"

_log: Final = logging.getLogger(__name__)


def key_manager(person: Annotated[Person, Depends(current_person)]) -> ApiKeyPrincipal:
    """Resolve the caller's authority over their org's keys, which only an owner has.

    Args:
        person: The signed-in caller; an API key is refused before this runs.

    Returns:
        The principal, holding no permission unless the caller owns the org now.
    """
    member = current_membership(get_settings(), org_id=person.org_id, user_id=person.user_id)
    return ApiKeyPrincipal(
        tenant_id=person.org_id,
        user_id=person.user_id,
        permissions=frozenset({DEFAULT_MANAGE_PERMISSION}) if member and member.role == "owner" else frozenset(),
        scopes=ROLE_SCOPES[member.role] if member else frozenset(),
    )


async def _log_change(event: ApiKeyEvent) -> None:
    """Log a key change by its ids, never its secret or hash.

    Args:
        event: The change.
    """
    _log.info(
        "API key %s",
        event.change,
        extra={"org_id": event.tenant_id, "key_id": event.key_id, "actor_id": event.principal.user_id},
    )


def build_routers(settings: Settings) -> Sequence[APIRouter]:
    """Build the key management routes over the settings' key table.

    Args:
        settings: The resolved application settings.

    Returns:
        The routers.
    """
    store = api_key_store(settings)

    async def check_room(event: ApiKeyEvent) -> None:
        """Refuse a new key once the org holds as many usable ones as it may.

        Args:
            event: The change about to happen.

        Raises:
            HTTPException: 409 when the org has no room for another key.
        """
        if event.change != "created":
            return
        held = await run_in_threadpool(store.list_for_tenant, event.tenant_id)
        if sum(record.is_usable() for record in held) >= MAX_LIVE_KEYS:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                {"message": "The organization has too many API keys. Revoke some first.", "error_code": TOO_MANY_KEYS},
            )

    router = APIRouter(prefix="/v1", tags=["api-keys"])
    router.include_router(
        api_key_router(
            store=store, principal=key_manager, scopes=SCOPES, before_change=check_room, on_change=_log_change
        )
    )
    return [router]
