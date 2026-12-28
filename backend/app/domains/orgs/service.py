"""What an org's people may do to its membership.

Any member may list the members, leave, and switch to another org they belong to. Only an owner
may invite, change roles or remove someone else. An org whose membership was never written
belongs to the account whose users row names it; that account's first change writes it down, and
a read never does.

An invite works only while its sender owns the org. A sender who stops being an owner has their
invites revoked right after, and again before they next become one, so a revocation that failed
in between never brings an old link back. The API keys a member made in the org are revoked when
they go.
"""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from webbpulse.dynamodb import new_ulid

from app.domains.alerts.email_confirmations import hash_secret, issue_token, parse_token
from app.domains.identity.addresses import is_reserved_address
from app.domains.identity.users import new_org_id
from app.domains.monitors.plans import MAX_SEATS
from app.domains.orgs.invite_mail import INVITE_TTL
from app.domains.orgs.membership import membership_of, owner_of
from app.domains.orgs.models import (
    AcceptedInvite,
    Invite,
    InviteCreate,
    Member,
    MemberList,
    OrgMembership,
    OrgMembershipList,
    Role,
    SwitchedOrg,
)
from app.domains.orgs.refusals import OrgRefusalError, Refusal
from app.domains.orgs.repository import iso

if TYPE_CHECKING:
    from collections.abc import Callable

    from webbpulse.identity.users import DynamoUsersRepository

    from app.domains.alerts.email_confirmations import EmailRecipientRepository
    from app.domains.apikeys.store import HourlyApiKeyStore
    from app.domains.identity.users import WatchlampUser
    from app.domains.orgs.invite_mail import InviteMailer
    from app.domains.orgs.repository import OrgRepository
    from app.tenancy import Person

MAX_PENDING_INVITES: Final = 100
"""The most invites an org may have pending, which bounds the plans without a seat limit."""

MAX_TOKEN_LENGTH: Final = 1024
"""The longest token read from an invite link; a real one is far shorter."""

_log: Final = logging.getLogger(__name__)


def _utc_now() -> datetime:
    """Return the current time.

    Returns:
        Now, in UTC.
    """
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class OrgService:
    """Membership and invites of the caller's org.

    Attributes:
        repository: Holds members, invites and rosters.
        users: Reads accounts.
        recipients: Knows which addresses reported the org's email as spam.
        mailer: Emails invite links.
        api_keys: Holds the org's API keys.
        clock: The current time.
    """

    repository: OrgRepository
    users: DynamoUsersRepository[WatchlampUser]
    recipients: EmailRecipientRepository
    mailer: InviteMailer
    api_keys: HourlyApiKeyStore
    clock: Callable[[], datetime] = field(default=_utc_now)

    def _caller(self, person: Person) -> Member:
        """Return the caller's membership without writing anything.

        Args:
            person: The caller.

        Returns:
            The membership.

        Raises:
            OrgRefusalError: `NOT_A_MEMBER` when the caller is not, or is no longer, in the org.
        """
        member = membership_of(self.repository, self.users, org_id=person.org_id, user_id=person.user_id)
        if member is None:
            raise OrgRefusalError(Refusal.NOT_A_MEMBER)
        return member

    def _owner(self, person: Person) -> Member:
        """Return the caller's membership, refusing anyone but an owner.

        Args:
            person: The caller.

        Returns:
            The membership.

        Raises:
            OrgRefusalError: `NOT_A_MEMBER` or `OWNER_REQUIRED`.
        """
        caller = self._caller(person)
        if caller.role != "owner":
            raise OrgRefusalError(Refusal.OWNER_REQUIRED)
        return caller

    def _write_down(self, org_id: str, owner: Member) -> None:
        """Write the org's first membership if it was never written.

        Args:
            org_id: The org.
            owner: Its owner.
        """
        if not self.repository.has_roster(org_id):
            self.repository.start_roster(org_id, owner)

    def _revoke_invites_from(self, org_id: str, sender_id: str) -> None:
        """Revoke every pending invite one account sent in an org.

        Args:
            org_id: The org.
            sender_id: The account.
        """
        for invite in self.repository.invites(org_id, now=self.clock()):
            if invite.invited_by == sender_id and self.repository.revoke_invite(org_id, invite.invite_id):
                _log.info(
                    "org invite revoked with its sender's ownership",
                    extra={"org_id": org_id, "member_id": sender_id, "invite_id": invite.invite_id},
                )

    def members(self, person: Person) -> MemberList:
        """List the org's members.

        Args:
            person: The caller, any member.

        Returns:
            The members and the plan's seat limit.
        """
        caller = self._caller(person)
        stored = self.repository.members(person.org_id)
        return MemberList(items=stored or [caller], seat_limit=MAX_SEATS[self.repository.plan(person.org_id)])

    def memberships(self, person: Person) -> OrgMembershipList:
        """List the orgs the caller belongs to, whichever of them the access token names.

        Args:
            person: The caller.

        Returns:
            The orgs, the one joined first leading. None is current when the caller was removed
            from the org the token names.
        """
        user = self.users.get(person.user_id)
        stored = self.repository.orgs_of(person.user_id)
        unwritten = [user.org_id] if user is not None and user.org_id not in stored else []
        found = [
            (org_id, membership_of(self.repository, self.users, org_id=org_id, user_id=person.user_id))
            for org_id in (*stored, *unwritten)
        ]
        items = [
            OrgMembership(org_id=org_id, role=member.role, joined_at=member.joined_at, current=org_id == person.org_id)
            for org_id, member in found
            if member is not None
        ]
        return OrgMembershipList(items=sorted(items, key=lambda item: (item.joined_at, item.org_id)))

    def switch(self, person: Person, org_id: str) -> SwitchedOrg:
        """Act in another org the caller belongs to, from the next access token.

        The org left behind is written down first if it never was, so the caller can return to it.

        Args:
            person: The caller.
            org_id: The org to act in.

        Returns:
            The org and the caller's role in it.

        Raises:
            OrgRefusalError: `NOT_FOUND` when the caller is not in the org, whether or not it
                exists, or `CONFLICT` when the account moved meanwhile.
        """
        member = membership_of(self.repository, self.users, org_id=org_id, user_id=person.user_id)
        user = self.users.get(person.user_id)
        if member is None or user is None:
            raise OrgRefusalError(Refusal.NOT_FOUND)
        if user.org_id != org_id:
            self._write_down(user.org_id, owner_of(user))
            self.repository.switch(user.id, old=user.org_id, new=org_id)
            _log.info(
                "account switched org", extra={"org_id": org_id, "from_org_id": user.org_id, "member_id": user.id}
            )
        return SwitchedOrg(org_id=org_id, role=member.role)

    def change_role(self, person: Person, user_id: str, role: Role) -> Member:
        """Change a member's role, revoking the pending invites of an owner who is demoted.

        Args:
            person: The caller, an owner.
            user_id: The member.
            role: The role to give.

        Returns:
            The member as it now is.

        Raises:
            OrgRefusalError: When the caller is not an owner, the org has no such member, or
                the last owner would be demoted.
        """
        self._write_down(person.org_id, self._owner(person))
        member = self.repository.member(person.org_id, user_id)
        if member is None:
            raise OrgRefusalError(Refusal.NOT_FOUND)
        if member.role == role:
            return member
        if role == "owner":
            self._revoke_invites_from(person.org_id, user_id)
        changed = self.repository.change_role(person.org_id, member, role, actor_id=person.user_id)
        _log.info(
            "org member role changed",
            extra={"org_id": person.org_id, "actor_id": person.user_id, "member_id": user_id, "role": role},
        )
        if role == "member":
            self._revoke_invites_from(person.org_id, user_id)
        return changed

    def remove(self, person: Person, user_id: str) -> None:
        """Remove a member, or leave.

        An account that acted in this org next acts in the one it has belonged to longest, or
        in a new empty org of its own. The pending invites it sent and the API keys it
        made in this org are revoked.

        Args:
            person: The caller: an owner, or the member leaving.
            user_id: The member to remove.

        Raises:
            OrgRefusalError: When the caller may not, the org has no such member, or the last
                owner would go.
        """
        org_id = person.org_id
        caller = self._caller(person) if user_id == person.user_id else self._owner(person)
        self._write_down(org_id, caller)
        member = self.repository.member(org_id, user_id)
        if member is None:
            raise OrgRefusalError(Refusal.NOT_FOUND)
        user = self.users.get(user_id)
        self.repository.remove(
            org_id,
            member,
            actor_id=person.user_id,
            acts_in=user.org_id if user is not None else None,
            other_org=self.repository.other_org(user_id, org_id),
            fresh_org=new_org_id(),
        )
        _log.info("org member removed", extra={"org_id": org_id, "actor_id": person.user_id, "member_id": user_id})
        revoked = self.api_keys.revoke_all_of_member(org_id, user_id)
        if revoked:
            _log.info(
                "API keys revoked with their maker's membership",
                extra={"org_id": org_id, "member_id": user_id, "revoked": revoked},
            )
        self._revoke_invites_from(org_id, user_id)

    def invites(self, person: Person) -> list[Invite]:
        """List the org's pending invites.

        Args:
            person: The caller, an owner.

        Returns:
            The invites.
        """
        self._owner(person)
        return self.repository.invites(person.org_id, now=self.clock())

    def _check_invitable(self, org_id: str, address: str, now: datetime) -> None:
        """Refuse an address the org may not invite.

        Args:
            org_id: The org.
            address: The address, lowercased.
            now: The current time.

        Raises:
            OrgRefusalError: Why not.
        """
        if is_reserved_address(address):
            raise OrgRefusalError(Refusal.INVALID_EMAIL)
        members = self.repository.members(org_id)
        if any(member.email == address for member in members):
            raise OrgRefusalError(Refusal.ALREADY_MEMBER)
        pending = self.repository.invites(org_id, now=now)
        if any(invite.email == address for invite in pending):
            raise OrgRefusalError(Refusal.ALREADY_INVITED)
        seats = MAX_SEATS[self.repository.plan(org_id)]
        if seats is not None and len(members) + len(pending) >= seats:
            raise OrgRefusalError(Refusal.SEAT_LIMIT)
        if len(pending) >= MAX_PENDING_INVITES:
            raise OrgRefusalError(Refusal.TOO_MANY_INVITES)
        self._check_not_complained(org_id, address)

    def _check_not_complained(self, org_id: str, address: str) -> None:
        """Refuse an address that reported the org's email as spam.

        Args:
            org_id: The org.
            address: The address.

        Raises:
            OrgRefusalError: `RECIPIENT_COMPLAINED`.
        """
        record = self.recipients.find(org_id, address)
        if record is not None and record.unconfirmed_reason == "complaint":
            raise OrgRefusalError(Refusal.RECIPIENT_COMPLAINED)

    def _deliver(self, org_id: str, invite: Invite, *, inviter: str, token: str, token_hash: str) -> Invite:
        """Email an invite's stored link and record the send.

        Args:
            org_id: The org.
            invite: The invite.
            inviter: The address of the owner inviting.
            token: The link's token.
            token_hash: Its stored hash.

        Returns:
            The invite, with `last_sent_at` moved only when the provider took the email.
        """
        if not self.mailer.send(org_id, invite.email, inviter=inviter, token=token):
            return invite
        sent_at = iso(self.clock())
        self.repository.mark_invite_sent(org_id, invite.invite_id, token_hash=token_hash, sent_at=sent_at)
        return invite.model_copy(update={"last_sent_at": sent_at})

    def invite(self, person: Person, body: InviteCreate) -> Invite:
        """Create an invite and email its link.

        The invite is kept when the email fails, with no `last_sent_at`, and can be resent.

        Args:
            person: The caller, an owner.
            body: Who to invite and as what.

        Returns:
            The invite.

        Raises:
            OrgRefusalError: When the caller is not an owner, the address may not be invited,
                the org has no seat left, or it may not be emailed now.
        """
        org_id, now = person.org_id, self.clock()
        owner = self._owner(person)
        self._write_down(org_id, owner)
        self._check_invitable(org_id, body.email, now)
        self.mailer.reserve(org_id, body.email, now=now)
        invite_id, expires = new_ulid(), now + INVITE_TTL
        token, token_hash = issue_token(org_id, invite_id)
        invite = Invite(
            invite_id=invite_id,
            email=body.email,
            role=body.role,
            invited_by=person.user_id,
            created_at=iso(now),
            expires_at=iso(expires),
        )
        try:
            self.repository.put_invite(org_id, invite, token_hash=token_hash, expires=expires)
        except OrgRefusalError:
            self.repository.clear_mail_cooldown(org_id, body.email)
            raise
        _log.info("org invite created", extra={"org_id": org_id, "actor_id": person.user_id, "invite_id": invite_id})
        return self._deliver(org_id, invite, inviter=owner.email, token=token, token_hash=token_hash)

    def resend(self, person: Person, invite_id: str) -> Invite:
        """Email an invite a new link, which replaces the one before and restarts its expiry.

        Args:
            person: The caller, an owner.
            invite_id: The invite.

        Returns:
            The invite.

        Raises:
            OrgRefusalError: When the caller is not an owner, the org has no such invite, the
                address may not be emailed now, or the provider did not take the email.
        """
        org_id, now = person.org_id, self.clock()
        owner = self._owner(person)
        stored = self.repository.invite(org_id, invite_id, now=now)
        if stored is None:
            raise OrgRefusalError(Refusal.NOT_FOUND)
        self._check_not_complained(org_id, stored.invite.email)
        self.mailer.reserve(org_id, stored.invite.email, now=now)
        expires = now + INVITE_TTL
        token, token_hash = issue_token(org_id, invite_id)
        self.repository.renew_invite(org_id, stored, token_hash=token_hash, expires=expires)
        renewed = stored.invite.model_copy(update={"expires_at": iso(expires), "last_sent_at": None})
        sent = self._deliver(org_id, renewed, inviter=owner.email, token=token, token_hash=token_hash)
        if sent.last_sent_at is None:
            raise OrgRefusalError(Refusal.EMAIL_SEND_FAILED)
        return sent

    def revoke(self, person: Person, invite_id: str) -> None:
        """Revoke an invite, so its link stops working.

        Args:
            person: The caller, an owner.
            invite_id: The invite.

        Raises:
            OrgRefusalError: When the caller is not an owner or the org has no such invite.
        """
        self._owner(person)
        if not self.repository.revoke_invite(person.org_id, invite_id):
            raise OrgRefusalError(Refusal.NOT_FOUND)
        _log.info(
            "org invite revoked",
            extra={"org_id": person.org_id, "actor_id": person.user_id, "invite_id": invite_id},
        )

    def accept(self, person: Person, token: str) -> AcceptedInvite:
        """Join the org an emailed link names, and act in it from the next access token.

        The account keeps its membership of the org it acted in before.

        Args:
            person: The caller, signed in as the address invited.
            token: The link's token.

        Returns:
            The org joined.

        Raises:
            OrgRefusalError: `INVALID_INVITE` when the token is malformed, unknown, used,
                revoked or expired or its sender no longer owns the org, `WRONG_ACCOUNT` when it
                was sent to another address, `ALREADY_MEMBER`, or `SEAT_LIMIT` when the org has no seat left.
        """
        now = self.clock()
        claim = parse_token(token) if len(token) <= MAX_TOKEN_LENGTH else None
        stored = self.repository.invite(claim.org_id, claim.address, now=now) if claim is not None else None
        if claim is None or stored is None or not hmac.compare_digest(stored.token_hash, hash_secret(claim.secret)):
            raise OrgRefusalError(Refusal.INVALID_INVITE)
        sender = self.repository.member(claim.org_id, stored.invite.invited_by)
        if sender is None or sender.role != "owner":
            raise OrgRefusalError(Refusal.INVALID_INVITE)
        user = self.users.get(person.user_id)
        if user is None or user.email_lower != stored.invite.email:
            raise OrgRefusalError(Refusal.WRONG_ACCOUNT)
        if self.repository.member(claim.org_id, user.id) is not None:
            raise OrgRefusalError(Refusal.ALREADY_MEMBER)
        self._write_down(user.org_id, owner_of(user))
        role = stored.invite.role
        if role == "owner":
            self._revoke_invites_from(claim.org_id, user.id)
        self.repository.accept(
            claim.org_id,
            stored,
            Member(user_id=user.id, email=user.email_lower, role=role, joined_at=iso(now)),
            acts_in=user.org_id,
            max_seats=MAX_SEATS[self.repository.plan(claim.org_id)],
            now=now,
        )
        _log.info(
            "org invite accepted",
            extra={"org_id": claim.org_id, "member_id": user.id, "invite_id": stored.invite.invite_id},
        )
        return AcceptedInvite(org_id=claim.org_id, role=role)
