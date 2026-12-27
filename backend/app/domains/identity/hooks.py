"""Watchlamp's `IdentityHooks`: the package's `users` hooks plus the org claim."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from webbpulse.identity import E2E_USER_ATTRIBUTE, ConfirmationFailed, DynamoUsersHooks, LoginRejected
from webbpulse.identity.api_keys import TENANT_CLAIM
from webbpulse.identity.ephemeral_sweep import is_ephemeral_email

from app.domains.identity.addresses import is_reserved_address
from app.domains.identity.users import WatchlampUser

if TYPE_CHECKING:
    from collections.abc import Mapping

ORG_ATTRIBUTE: Final = "org_id"
"""The users row attribute holding the org an account is bound to."""

UNVERIFIED_MESSAGE: Final = "Check your email to confirm your address before signing in."
"""What the identity package answers any registration that must confirm its address first."""


def refuse_reserved_address(email: str, attributes: Mapping[str, Any]) -> None:
    """Refuse a new account on a reserved domain with the answer every registration gets.

    The package's own ephemeral e2e users are let through. Their marker is set by the server
    alone: the package strips it from whatever a registration sends.

    Args:
        email: The address the account would sign in with.
        attributes: The row attributes the identity package passed.

    Raises:
        LoginRejected: `EMAIL_VERIFICATION_REQUIRED`, so the refusal does not tell a caller
            that the domain is reserved.
    """
    ephemeral = attributes.get(E2E_USER_ATTRIBUTE) is True and is_ephemeral_email(email)
    if is_reserved_address(email) and not ephemeral:
        raise LoginRejected(UNVERIFIED_MESSAGE, error_code="EMAIL_VERIFICATION_REQUIRED", status_code=403)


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

        Raises:
            LoginRejected: When the address is on a reserved domain.
        """
        refuse_reserved_address(email, attributes)
        record = {name: value for name, value in attributes.items() if name != ORG_ATTRIBUTE}
        return super().create_user(email=email, attributes=record)

    def change_email(self, user_id: str, email: str) -> None:
        """Move an account to a new sign-in address, unless its domain is reserved.

        Args:
            user_id: The account's id.
            email: The new address.

        Raises:
            ConfirmationFailed: When the address is on a reserved domain, answered as any
                other link that no longer works.
        """
        if is_reserved_address(email):
            reason = "reserved_address"
            raise ConfirmationFailed(reason)
        super().change_email(user_id, email)
