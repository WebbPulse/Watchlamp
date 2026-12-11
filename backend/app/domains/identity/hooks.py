"""Watchlamp's `IdentityHooks`: the package's `users` hooks plus the org claim."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from webbpulse.identity import DynamoUsersHooks
from webbpulse.identity.api_keys import TENANT_CLAIM

from app.domains.identity.users import WatchlampUser

if TYPE_CHECKING:
    from collections.abc import Mapping

ORG_ATTRIBUTE: Final = "org_id"
"""The users row attribute holding the org an account is bound to."""


class WatchlampIdentityHooks(DynamoUsersHooks[WatchlampUser]):
    """`DynamoUsersHooks` over `WatchlampUser`, stamping the account's org on its tokens."""

    def claims_for(self, user: Mapping[str, Any]) -> Mapping[str, Any]:
        """Return the tenant claim naming the account's org, which `claims_tenant` reads.

        Args:
            user: The users row, as the load hooks returned it.

        Returns:
            The tenant claim, or no claims for a row bound to no org.
        """
        org_id = str(user.get(ORG_ATTRIBUTE) or "").strip()
        return {TENANT_CLAIM: org_id} if org_id else {}

    def create_user(self, *, email: str, attributes: Mapping[str, Any]) -> Mapping[str, Any]:
        """Create a users row in a new org of its own, ignoring any org the caller named.

        Args:
            email: The account's sign-in address.
            attributes: Further row attributes from the registration.

        Returns:
            The created users row.
        """
        record = {name: value for name, value in attributes.items() if name != ORG_ATTRIBUTE}
        return super().create_user(email=email, attributes=record)
