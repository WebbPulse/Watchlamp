"""The org a request acts in, shared by every tenant-scoped router.

The org is the one the verified credential is bound to, never one the client names, so no
request can reach another org's data.
"""

from typing import Annotated, Final

from fastapi import Depends, HTTPException, status
from webbpulse.identity.claims import AuthorizerClaims
from webbpulse.identity.scopes import claims_or_api_key, claims_tenant

NO_ORGANIZATION: Final = "NO_ORGANIZATION"

_claims = claims_or_api_key()


async def current_org(claims: Annotated[AuthorizerClaims, Depends(_claims)]) -> str:
    """Return the org the verified credential is bound to.

    Args:
        claims: The verified claims for this request.

    Returns:
        The org id.

    Raises:
        HTTPException: 403 when the credential is bound to no org.
    """
    org_id = claims_tenant(claims)
    if not org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"message": "This credential is not bound to an organization.", "error_code": NO_ORGANIZATION},
        )
    return org_id
