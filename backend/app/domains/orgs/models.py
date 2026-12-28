"""Members and invites as stored and as the API shows them."""

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.domains.alerts.sinks.email import validate_address

Role = Literal["owner", "member"]

MAX_ORG_ID_LENGTH: Final = 64
"""The longest org id read from a request; a real one is a UUID or a ULID."""


class Member(BaseModel):
    """One account's membership of an org.

    A validation error omits the stored values, so a logged traceback never names the address.

    Attributes:
        user_id: The account.
        email: The account's address when it joined.
        role: `owner` manages members, invites and roles; `member` does not.
        joined_at: When it joined.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    user_id: str
    email: str
    role: Role
    joined_at: str


class MemberList(BaseModel):
    """Every member of the caller's org, oldest first.

    Attributes:
        items: The members.
        seat_limit: The most members the org's plan allows, None for no limit.
    """

    items: list[Member]
    seat_limit: int | None


class Invite(BaseModel):
    """One pending invite. Its link is only ever emailed, never returned.

    Attributes:
        invite_id: The invite.
        email: The address invited, lowercased.
        role: The role it grants.
        invited_by: The account that sent it.
        created_at: When it was created.
        expires_at: When its latest link stops working.
        last_sent_at: When it was last emailed, None when no send has succeeded.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    invite_id: str
    email: str
    role: Role
    invited_by: str
    created_at: str
    expires_at: str
    last_sent_at: str | None = None


class InviteList(BaseModel):
    """Every pending invite of the caller's org, oldest first."""

    items: list[Invite]


class InviteCreate(BaseModel):
    """Who to invite and as what.

    Attributes:
        email: The address to invite.
        role: The role to grant on accepting.
    """

    model_config = ConfigDict(extra="forbid")

    email: str
    role: Role = "member"

    @field_validator("email")
    @classmethod
    def _plain_address(cls, value: str) -> str:
        """Accept one plain address and lowercase it.

        Args:
            value: The address as given.

        Returns:
            The address, lowercased.
        """
        return validate_address(value).lower()


class RoleUpdate(BaseModel):
    """The role to give a member."""

    model_config = ConfigDict(extra="forbid")

    role: Role


class AcceptRequest(BaseModel):
    """The token an invite page read from its URL fragment."""

    model_config = ConfigDict(extra="forbid")

    token: SecretStr


class OrgMembership(BaseModel):
    """One org the caller belongs to.

    Attributes:
        org_id: The org.
        role: The role held in it.
        joined_at: When the caller joined.
        current: Whether it is the org this request's access token acts in.
    """

    org_id: str
    role: Role
    joined_at: str
    current: bool


class OrgMembershipList(BaseModel):
    """Every org the caller belongs to, the one joined first leading."""

    items: list[OrgMembership]


class SwitchRequest(BaseModel):
    """The org to act in."""

    model_config = ConfigDict(extra="forbid")

    org_id: str = Field(min_length=1, max_length=MAX_ORG_ID_LENGTH)


class SwitchedOrg(BaseModel):
    """The org the caller now acts in, once they refresh their access token.

    Attributes:
        org_id: The org.
        role: The role held in it.
    """

    org_id: str
    role: Role


class AcceptedInvite(BaseModel):
    """The org an invitee now acts in, once they refresh their access token.

    Attributes:
        org_id: The org joined.
        role: The role held in it.
    """

    org_id: str
    role: Role
