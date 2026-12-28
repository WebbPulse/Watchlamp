"""Watchlamp's account row: the package's `User` plus the org every token is bound to."""

from __future__ import annotations

from pydantic import Field
from webbpulse.dynamodb import new_ulid
from webbpulse.identity.users import User


def new_org_id() -> str:
    """Mint the id of a new account's own org.

    Returns:
        A fresh ULID, the canonical form `webbpulse.tenancy.core.parse_org_id` accepts.
    """
    return new_ulid()


class WatchlampUser(User):
    """One person's Watchlamp account, bound to exactly one org.

    Attributes:
        org_id: The org this account acts in, stamped on every access token as the tenant
            claim the tenant routes read. A new account gets an org of its own.
            Accounts created before ids were ULIDs keep their UUID org, so any non-empty
            id is valid here.
    """

    org_id: str = Field(default_factory=new_org_id, min_length=1)
