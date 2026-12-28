"""Whether an account is in an org, and as what, without writing anything."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.orgs.models import Member
from app.domains.orgs.repository import iso

if TYPE_CHECKING:
    from webbpulse.identity.users import DynamoUsersRepository

    from app.domains.identity.users import WatchlampUser
    from app.domains.orgs.repository import OrgRepository


def owner_of(user: WatchlampUser) -> Member:
    """Describe an account as the owner of an org whose membership was never written.

    Args:
        user: The account.

    Returns:
        The membership.
    """
    return Member(user_id=user.id, email=user.email_lower, role="owner", joined_at=iso(user.created_at))


def membership_of(
    repository: OrgRepository, users: DynamoUsersRepository[WatchlampUser], *, org_id: str, user_id: str
) -> Member | None:
    """Read an account's current membership of an org.

    An org whose membership was never written belongs to the account whose users row names it.

    Args:
        repository: Holds members and rosters.
        users: Reads accounts.
        org_id: The org.
        user_id: The account.

    Returns:
        The membership, or None when the account is not, or is no longer, in the org.
    """
    member = repository.member(org_id, user_id)
    if member is not None:
        return member
    user = users.get(user_id)
    if user is None or user.org_id != org_id or repository.has_roster(org_id):
        return None
    return owner_of(user)
