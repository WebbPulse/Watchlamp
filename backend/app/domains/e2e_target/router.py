"""`/e2e/target/{target_id}`: a URL a staging e2e case can take down and bring back.

The app includes this router on staging alone (`app.wiring`), and `infra/e2e_target.tf` gives
only the staging gateway route keys for it. Reading a target needs no credential, because the
prober sends none: the id is 128 random bits, and the answer carries nothing but its status.
Writing one needs a tenant's token behind the staging gate. The routes stay out of the OpenAPI
document, which describes the product.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from pydantic import BaseModel, ConfigDict

from app.domains.e2e_target.repository import (
    E2ETargetRepository,
    TargetStatus,
    e2e_target_repository,
    utc_now,
)
from app.settings import get_settings
from app.tenancy import current_org

TARGET_PATH: Final = "/e2e/target/{target_id}"
TARGET_NOT_FOUND: Final = "E2E_TARGET_NOT_FOUND"
NO_STORE: Final = {"Cache-Control": "no-store"}

router = APIRouter(include_in_schema=False)


class TargetSwitch(BaseModel):
    """What a target answers from now on.

    Attributes:
        status: 200 for up, 503 for down.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: TargetStatus


def get_repository() -> E2ETargetRepository:
    """Return the target repository for the process-wide settings.

    Returns:
        The repository.
    """
    return e2e_target_repository(get_settings())


TargetId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
OrgId = Annotated[str, Depends(current_org)]
Repo = Annotated[E2ETargetRepository, Depends(get_repository)]
Now = Annotated[datetime, Depends(utc_now)]


def _not_found() -> HTTPException:
    """Build the 404 for a target that is missing, expired or another org's.

    Returns:
        The error.
    """
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"message": "No such target.", "error_code": TARGET_NOT_FOUND},
    )


@router.get(TARGET_PATH)
def read_target(target_id: TargetId, repository: Repo, now: Now) -> Response:
    """Answer with the target's status and no body.

    Args:
        target_id: The target.
        repository: The target repository.
        now: The current time.

    Returns:
        An empty 200 or 503.

    Raises:
        HTTPException: 404 when the target does not exist or has expired.
    """
    answer = repository.status(target_id, now)
    if answer is None:
        raise _not_found()
    return Response(status_code=answer, headers=NO_STORE)


@router.put(TARGET_PATH, status_code=status.HTTP_204_NO_CONTENT)
def switch_target(target_id: TargetId, body: TargetSwitch, org_id: OrgId, repository: Repo, now: Now) -> None:
    """Create a target, or change what one of the caller's own answers.

    Args:
        target_id: The target.
        body: What it answers from now on.
        org_id: The caller's org.
        repository: The target repository.
        now: The current time.

    Raises:
        HTTPException: 404 when another org made the target.
    """
    if not repository.switch(org_id, target_id, body.status, now):
        raise _not_found()


@router.delete(TARGET_PATH, status_code=status.HTTP_204_NO_CONTENT)
def delete_target(target_id: TargetId, org_id: OrgId, repository: Repo) -> None:
    """Delete one of the caller's own targets.

    Args:
        target_id: The target.
        org_id: The caller's org.
        repository: The target repository.

    Raises:
        HTTPException: 404 when the caller has no such target.
    """
    if not repository.remove(org_id, target_id):
        raise _not_found()
