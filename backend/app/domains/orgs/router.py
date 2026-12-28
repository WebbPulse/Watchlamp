"""The org membership router: `/v1/org/members`, `/v1/org/invites`, `/v1/org/memberships` and `/v1/org/switch`.

The org is the one the verified credential is bound to, except on accept, where the emailed
token names it, and on switch, where the body names one the caller must belong to. An API key
is refused everywhere: membership is changed by a signed-in person.
"""

from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, status
from webbpulse.identity.users import DynamoUsersRepository

from app.domains.alerts.email_confirmations import daily_email_cap, email_recipient_repository
from app.domains.alerts.ses import EmailSender, SesEmailSender
from app.domains.apikeys.store import api_key_store
from app.domains.identity.users import WatchlampUser
from app.domains.orgs.invite_mail import InviteMailer
from app.domains.orgs.models import (
    AcceptedInvite,
    AcceptRequest,
    Invite,
    InviteCreate,
    InviteList,
    Member,
    MemberList,
    OrgMembershipList,
    RoleUpdate,
    SwitchedOrg,
    SwitchRequest,
)
from app.domains.orgs.refusals import OrgRefusalError, Refusal
from app.domains.orgs.repository import org_repository
from app.domains.orgs.service import OrgService
from app.settings import get_settings
from app.tenancy import Person, current_person

REFUSALS: Final[dict[Refusal, tuple[int, str]]] = {
    Refusal.NOT_A_MEMBER: (status.HTTP_403_FORBIDDEN, "You are not a member of this organization. Sign in again."),
    Refusal.OWNER_REQUIRED: (status.HTTP_403_FORBIDDEN, "Only an owner of the organization can do this."),
    Refusal.NOT_FOUND: (status.HTTP_404_NOT_FOUND, "Not found."),
    Refusal.LAST_OWNER: (
        status.HTTP_409_CONFLICT,
        "The organization needs an owner. Make someone else an owner first.",
    ),
    Refusal.CONFLICT: (status.HTTP_409_CONFLICT, "The membership changed meanwhile. Reload and try again."),
    Refusal.ALREADY_MEMBER: (status.HTTP_409_CONFLICT, "This person is already a member."),
    Refusal.ALREADY_INVITED: (status.HTTP_409_CONFLICT, "This address already has a pending invite."),
    Refusal.TOO_MANY_INVITES: (status.HTTP_409_CONFLICT, "Too many invites are pending. Revoke some first."),
    Refusal.SEAT_LIMIT: (status.HTTP_403_FORBIDDEN, "The organization's plan has no seat left."),
    Refusal.INVALID_EMAIL: (status.HTTP_422_UNPROCESSABLE_CONTENT, "This address cannot receive email."),
    Refusal.RECIPIENT_COMPLAINED: (
        status.HTTP_409_CONFLICT,
        "This address reported your organization's email as spam, so it cannot be emailed.",
    ),
    Refusal.INVALID_INVITE: (
        status.HTTP_400_BAD_REQUEST,
        "This invite is no longer valid. Ask an owner to send another.",
    ),
    Refusal.WRONG_ACCOUNT: (
        status.HTTP_403_FORBIDDEN,
        "This invite was sent to another address. Sign in with that address to accept it.",
    ),
    Refusal.RESEND_COOLDOWN: (status.HTTP_429_TOO_MANY_REQUESTS, "This address was emailed recently. Try again later."),
    Refusal.EMAIL_CAP_REACHED: (
        status.HTTP_429_TOO_MANY_REQUESTS,
        "The organization has reached its daily email limit. Try again tomorrow.",
    ),
    Refusal.EMAIL_SEND_FAILED: (status.HTTP_502_BAD_GATEWAY, "The invite email could not be sent. Try again later."),
    Refusal.EMAIL_UNAVAILABLE: (status.HTTP_503_SERVICE_UNAVAILABLE, "Email is not available right now."),
}
"""The status and message each refusal answers with."""

router = APIRouter(prefix="/v1/org", tags=["org"])


def _http(error: OrgRefusalError) -> HTTPException:
    """Turn a refusal into its response.

    Args:
        error: The refusal.

    Returns:
        The exception to raise.
    """
    status_code, message = REFUSALS[error.refusal]
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after is not None else None
    return HTTPException(status_code, {"message": message, "error_code": error.refusal.value}, headers)


def get_sender() -> EmailSender:
    """Return the sender invites go through, the seam tests replace.

    Returns:
        The SES sender.
    """
    return SesEmailSender(configuration_set=get_settings().alert_email_configuration_set, single_attempt=True)


def get_service(sender: Annotated[EmailSender, Depends(get_sender)]) -> OrgService:
    """Return the membership service for the process settings.

    Args:
        sender: Sends the invite emails.

    Returns:
        The service.
    """
    settings = get_settings()
    repository = org_repository(settings)
    recipients = email_recipient_repository(settings)
    return OrgService(
        repository=repository,
        users=DynamoUsersRepository(
            model=WatchlampUser, prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url
        ),
        recipients=recipients,
        mailer=InviteMailer(
            repository=repository,
            sender=sender,
            from_address=settings.alert_email_from,
            dashboard_url=settings.dashboard_url,
            cap=daily_email_cap(settings, recipients),
        ),
        api_keys=api_key_store(settings),
    )


Caller = Annotated[Person, Depends(current_person)]
Service = Annotated[OrgService, Depends(get_service)]


@router.get("/memberships")
def list_memberships(person: Caller, service: Service) -> OrgMembershipList:
    """List the orgs you belong to. `current` marks the one your access token acts in."""
    return service.memberships(person)


@router.post("/switch")
def switch_org(body: SwitchRequest, person: Caller, service: Service) -> SwitchedOrg:
    """Act in another org you belong to. Refresh the access token afterwards to act in it."""
    try:
        return service.switch(person, body.org_id)
    except OrgRefusalError as error:
        raise _http(error) from None


@router.get("/members")
def list_members(person: Caller, service: Service) -> MemberList:
    """List the members of the caller's org, oldest first."""
    try:
        return service.members(person)
    except OrgRefusalError as error:
        raise _http(error) from None


@router.patch("/members/{user_id}")
def change_member_role(user_id: str, body: RoleUpdate, person: Caller, service: Service) -> Member:
    """Change a member's role. The last owner cannot be demoted."""
    try:
        return service.change_role(person, user_id, body.role)
    except OrgRefusalError as error:
        raise _http(error) from None


@router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(user_id: str, person: Caller, service: Service) -> None:
    """Remove a member, or leave by naming yourself. The last owner cannot go."""
    try:
        service.remove(person, user_id)
    except OrgRefusalError as error:
        raise _http(error) from None


@router.get("/invites")
def list_invites(person: Caller, service: Service) -> InviteList:
    """List the org's pending invites, oldest first."""
    try:
        return InviteList(items=service.invites(person))
    except OrgRefusalError as error:
        raise _http(error) from None


@router.post("/invites", status_code=status.HTTP_201_CREATED)
def create_invite(body: InviteCreate, person: Caller, service: Service) -> Invite:
    """Invite an address and email it a link. A null `last_sent_at` means the email failed; resend it."""
    try:
        return service.invite(person, body)
    except OrgRefusalError as error:
        raise _http(error) from None


@router.post("/invites/accept")
def accept_invite(body: AcceptRequest, person: Caller, service: Service) -> AcceptedInvite:
    """Join the org an emailed link names. Refresh the access token afterwards to act in it."""
    try:
        return service.accept(person, body.token.get_secret_value())
    except OrgRefusalError as error:
        raise _http(error) from None


@router.post("/invites/{invite_id}/resend")
def resend_invite(invite_id: str, person: Caller, service: Service) -> Invite:
    """Email an invite a new link, which replaces the one before."""
    try:
        return service.resend(person, invite_id)
    except OrgRefusalError as error:
        raise _http(error) from None


@router.delete("/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invite(invite_id: str, person: Caller, service: Service) -> None:
    """Revoke an invite, so its link stops working."""
    try:
        service.revoke(person, invite_id)
    except OrgRefusalError as error:
        raise _http(error) from None
