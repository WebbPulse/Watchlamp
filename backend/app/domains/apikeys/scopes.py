"""What an API key may do: read, write, and never more than the person who made it."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Final

from webbpulse.identity.users import DynamoUsersRepository

from app.domains.identity.users import WatchlampUser
from app.domains.orgs.membership import membership_of
from app.domains.orgs.repository import org_repository

if TYPE_CHECKING:
    from collections.abc import Mapping

    from webbpulse.identity.api_keys import ApiKeyRecord

    from app.domains.orgs.models import Member, Role
    from app.settings import Settings

READ: Final = "read"
"""Lets a key call the routes that only read."""

WRITE: Final = "write"
"""Lets a key call the routes that change something."""

SCOPES: Final = frozenset({READ, WRITE})
"""Every scope a key may carry."""

ROLE_SCOPES: Final[Mapping[Role, frozenset[str]]] = {"owner": SCOPES, "member": SCOPES}
"""The scopes each org role holds, which cap the keys its people made."""

SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
"""The HTTP methods that only read."""


def required_scope(method: str) -> str:
    """Return the scope a key needs for a request.

    Args:
        method: The HTTP method.

    Returns:
        The scope.
    """
    return READ if method.upper() in SAFE_METHODS else WRITE


def current_membership(settings: Settings, *, org_id: str, user_id: str) -> Member | None:
    """Read an account's membership of an org as it stands now.

    Args:
        settings: The settings naming the table prefix and endpoint.
        org_id: The org.
        user_id: The account.

    Returns:
        The membership, or None when the account is not in the org.
    """
    users = DynamoUsersRepository(
        model=WatchlampUser, prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url
    )
    return membership_of(org_repository(settings), users, org_id=org_id, user_id=user_id)


def _made_since_joining(record: ApiKeyRecord, member: Member) -> bool:
    """Report whether a key was made during its maker's current membership.

    Args:
        record: The key.
        member: Its maker's membership now.

    Returns:
        True when it was, False when the key is older or does not say when it was made.
    """
    if not record.created_at:
        return False
    return datetime.fromisoformat(record.created_at) >= datetime.fromisoformat(member.joined_at)


def live_scopes(settings: Settings, record: ApiKeyRecord) -> frozenset[str]:
    """Return the scopes a key's maker holds now, none once they have left the org.

    A key made before its maker last joined belongs to a membership that ended, so it holds
    nothing even when revoking it on their way out failed.

    Args:
        settings: The settings naming the table prefix and endpoint.
        record: The verified key.

    Returns:
        The scopes.
    """
    member = current_membership(settings, org_id=record.tenant_id, user_id=record.user_id)
    if member is None or not _made_since_joining(record, member):
        return frozenset()
    return ROLE_SCOPES[member.role]
