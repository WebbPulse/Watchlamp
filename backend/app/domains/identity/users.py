"""Watchlamp's account row: the package's `User` plus the org every token is bound to."""

from __future__ import annotations

import uuid

from pydantic import Field
from webbpulse.identity.users import User


def new_org_id() -> str:
    """Mint the id of a new account's own org.

    Returns:
        A fresh random org id.
    """
    return str(uuid.uuid4())


class WatchlampUser(User):
    """One person's Watchlamp account, bound to exactly one org.

    Attributes:
        org_id: The org this account acts in, stamped on every access token as the tenant
            claim the tenant routes read. A new account gets an org of its own.
    """

    org_id: str = Field(default_factory=new_org_id, min_length=1)
