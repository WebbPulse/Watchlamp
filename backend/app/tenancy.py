"""The org a request acts in, shared by every tenant-scoped router.

The org is the one the verified credential is bound to, never one the client names, so no
request can reach another org's data.
"""

from dataclasses import dataclass
from functools import partial
from typing import Annotated, Final

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from webbpulse.identity.claims import AuthorizerClaims
from webbpulse.identity.scopes import claims_or_api_key, claims_tenant, has_scopes, is_api_key_actor

from app.domains.apikeys.scopes import live_scopes, required_scope
from app.domains.apikeys.store import api_key_store
from app.settings import get_settings
from app.system_org import SYSTEM_ORG_ID

NO_ORGANIZATION: Final = "NO_ORGANIZATION"

PERSON_REQUIRED: Final = "PERSON_REQUIRED"

INSUFFICIENT_SCOPE: Final = "INSUFFICIENT_SCOPE"

IDENTITY_BEARER_SCHEME: Final = "IdentityBearer"

IDENTITY_BEARER: Final = HTTPBearer(
    auto_error=False,
    scheme_name=IDENTITY_BEARER_SCHEME,
    description="An identity access token or an API key, presented as a Bearer credential.",
)
"""The security scheme every tenant operation declares through `current_org`.

It reads nothing and refuses nothing: `_claims` stays the only place a credential is judged.
It exists so the OpenAPI document marks each tenant operation with a security requirement,
which is what clients and the e2e authorizer coverage group read to tell a protected
operation from a public one.
"""


async def _claims(request: Request) -> AuthorizerClaims:
    """Return the verified claims, from the gateway's authorizer or else from an API key.

    A key carries no more than its maker's membership allows at this moment.

    Args:
        request: The request.

    Returns:
        The claims.
    """
    settings = get_settings()
    verify = claims_or_api_key(store=api_key_store(settings), live_scopes=partial(live_scopes, settings))
    return await verify(request)


async def current_org(
    request: Request,
    claims: Annotated[AuthorizerClaims, Depends(_claims)],
    _credentials: Annotated[HTTPAuthorizationCredentials | None, Security(IDENTITY_BEARER)],
) -> str:
    """Return the org the verified credential is bound to, once an API key's scopes allow the request.

    Args:
        request: The request, whose method decides the scope an API key needs.
        claims: The verified claims for this request.
        _credentials: The bearer credential as the declared security scheme reads it, unused
            because `claims` already verified it.

    Returns:
        The org id.

    Raises:
        HTTPException: 403 when the credential is bound to no org or to the reserved system org, or is
            an API key without the scope this request needs.
    """
    org_id = claims_tenant(claims)
    if not org_id or org_id == SYSTEM_ORG_ID:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"message": "This credential is not bound to an organization.", "error_code": NO_ORGANIZATION},
        )
    if is_api_key_actor(claims) and not has_scopes(claims, [required_scope(request.method)]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"message": "This API key may not do this.", "error_code": INSUFFICIENT_SCOPE},
        )
    return org_id


@dataclass(frozen=True, slots=True)
class Person:
    """A signed-in person and the org their token is bound to.

    Attributes:
        org_id: The org.
        user_id: The account, from the token's subject.
    """

    org_id: str
    user_id: str


async def current_person(
    claims: Annotated[AuthorizerClaims, Depends(_claims)],
    org_id: Annotated[str, Depends(current_org)],
) -> Person:
    """Return the signed-in person making the request, refusing an API key.

    Args:
        claims: The verified claims for this request.
        org_id: The org the credential is bound to.

    Returns:
        The person and their org.

    Raises:
        HTTPException: 403 when the credential is an API key or names no subject.
    """
    user_id = str(claims.get("sub") or "").strip()
    if not user_id or is_api_key_actor(claims):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"message": "Sign in to do this. An API key cannot.", "error_code": PERSON_REQUIRED},
        )
    return Person(org_id=org_id, user_id=user_id)
