"""Org-keyed storage for members and invites on the single table.

An org's partition holds one item per member, one per pending invite and a roster item
counting members and owners. Every membership change moves the roster in the same
transaction, so the seat limit and the last owner hold under concurrent writes. A second item
under the account's own partition lists the orgs it belongs to. The same transaction moves
the org on the account's users row, which is what its next access token is bound to.

An org without a roster item has never had its membership changed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from math import ceil
from typing import TYPE_CHECKING, Any, Final

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import ConditionFailed, Repository, TransactionCanceled, ttl_at
from webbpulse.identity.users import users_repository

from app.db import TABLE
from app.domains.incidents.repository import org_pk
from app.domains.monitors.plans import Plan, parse_plan
from app.domains.monitors.repository import PLAN_SK
from app.domains.orgs.models import Invite, Member, Role
from app.domains.orgs.refusals import OrgRefusalError, Refusal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from app.settings import Settings

MEMBER_PREFIX: Final = "MEMBER#"
INVITE_PREFIX: Final = "INVITE#"
INVITE_MAIL_PREFIX: Final = "INVITEMAIL#"
ROSTER_SK: Final = "MEMBERS"

type GuardedAction = tuple[dict[str, Any], Refusal]
"""A transaction action and why the request is refused when its condition fails."""


def iso(moment: datetime) -> str:
    """Render a time as a second-precision UTC timestamp that sorts as text.

    Args:
        moment: An aware datetime.

    Returns:
        The timestamp, such as `2026-12-09T07:04:24Z`.
    """
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def user_pk(user_id: str) -> str:
    """Return the partition key listing the orgs an account belongs to.

    Args:
        user_id: The account.

    Returns:
        The partition key.
    """
    return f"USER#{user_id}"


def member_key(org_id: str, user_id: str) -> dict[str, str]:
    """Return the primary key of one membership.

    Args:
        org_id: The org.
        user_id: The account.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{MEMBER_PREFIX}{user_id}"}


def account_org_key(user_id: str, org_id: str) -> dict[str, str]:
    """Return the primary key of a membership as listed under its account.

    Args:
        user_id: The account.
        org_id: The org.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": user_pk(user_id), "SK": org_pk(org_id)}


def roster_key(org_id: str) -> dict[str, str]:
    """Return the primary key of an org's member and owner counts.

    Args:
        org_id: The org.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": ROSTER_SK}


def invite_key(org_id: str, invite_id: str) -> dict[str, str]:
    """Return the primary key of one invite.

    Args:
        org_id: The org.
        invite_id: The invite.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{INVITE_PREFIX}{invite_id}"}


def invite_mail_key(org_id: str, address: str) -> dict[str, str]:
    """Return the primary key of the cooldown on emailing one address an org's invites.

    Args:
        org_id: The org.
        address: The address.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{INVITE_MAIL_PREFIX}{address}"}


@dataclass(frozen=True, slots=True)
class StoredInvite:
    """An invite with the hash its link is checked against.

    Attributes:
        invite: What the API shows.
        token_hash: The SHA-256 of the latest link's secret.
        expires_epoch: When the latest link stops working, in epoch seconds.
    """

    invite: Invite
    token_hash: str
    expires_epoch: int


def _invite_from(item: Mapping[str, Any]) -> StoredInvite:
    """Read an invite back from a table item.

    Args:
        item: The stored item.

    Returns:
        The invite.
    """
    epoch = int(item["expires_at"])
    fields = {name: value for name, value in item.items() if name in Invite.model_fields}
    fields["expires_at"] = iso(datetime.fromtimestamp(epoch, UTC))
    return StoredInvite(Invite.model_validate(fields), str(item["token_hash"]), epoch)


class OrgRepository(Repository):
    """Members, invites and rosters, on the single table, and the org on each users row."""

    logical_name = TABLE

    def __init__(self, *, prefix: str, endpoint_url: str | None) -> None:
        """Point the repository at the main table and the identity users table.

        Args:
            prefix: The environment's table prefix.
            endpoint_url: The DynamoDB Local endpoint, None for AWS.
        """
        super().__init__(prefix=prefix, endpoint_url=endpoint_url)
        self._users = users_repository(prefix=prefix, endpoint_url=endpoint_url)

    def _commit(self, actions: Sequence[GuardedAction]) -> None:
        """Apply every action or none.

        Args:
            actions: The actions, each with the refusal its failed condition means.

        Raises:
            OrgRefusalError: The first failed condition's refusal, or `CONFLICT` when another
                request was writing the same items.
            TransactionCanceled: When DynamoDB cancelled for any other reason.
        """
        try:
            self.transact_write([action for action, _ in actions])
        except TransactionCanceled as error:
            for reason, (_, refusal) in zip(error.reasons, actions, strict=False):
                if reason.get("Code") == "ConditionalCheckFailed":
                    raise OrgRefusalError(refusal) from error
            if error.transaction_conflict:
                raise OrgRefusalError(Refusal.CONFLICT) from error
            raise

    def plan(self, org_id: str) -> Plan:
        """Return the org's plan, the default where billing has recorded none.

        Args:
            org_id: The org.

        Returns:
            The plan.
        """
        item = self.get({"PK": org_pk(org_id), "SK": PLAN_SK})
        return parse_plan(item.get("plan") if item is not None else None)

    def has_roster(self, org_id: str) -> bool:
        """Report whether the org's membership has ever been written.

        Args:
            org_id: The org.

        Returns:
            True when it has.
        """
        return self.get(roster_key(org_id), consistent=True) is not None

    def member(self, org_id: str, user_id: str) -> Member | None:
        """Read one membership.

        Args:
            org_id: The org.
            user_id: The account.

        Returns:
            The membership, or None when the account is not in the org.
        """
        item = self.get(member_key(org_id, user_id), consistent=True)
        return Member.model_validate(item) if item is not None else None

    def members(self, org_id: str) -> list[Member]:
        """List the org's members, oldest first.

        Args:
            org_id: The org.

        Returns:
            Every stored membership.
        """
        condition = Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(MEMBER_PREFIX)
        pages = self.query_pages(condition, consistent=True)
        found = [Member.model_validate(item) for item in self.iter_all(pages, reason="completeness-check")]
        return sorted(found, key=lambda member: (member.joined_at, member.user_id))

    def orgs_of(self, user_id: str) -> list[str]:
        """List the orgs an account belongs to, the one joined first leading.

        Args:
            user_id: The account.

        Returns:
            Every org whose stored membership names the account.
        """
        pages = self.query_pages(Key("PK").eq(user_pk(user_id)), consistent=True)
        rows = self.iter_all(pages, reason="completeness-check")
        return [str(item["org_id"]) for item in sorted(rows, key=lambda item: str(item["joined_at"]))]

    def other_org(self, user_id: str, org_id: str) -> str | None:
        """Return the org an account has belonged to longest, leaving one out.

        Args:
            user_id: The account.
            org_id: The org to leave out.

        Returns:
            The org, or None when the account belongs to no other.
        """
        return next((other for other in self.orgs_of(user_id) if other != org_id), None)

    def _membership_actions(self, org_id: str, member: Member) -> list[GuardedAction]:
        """Build the writes that add a membership to the org and to its account.

        Args:
            org_id: The org.
            member: The membership.

        Returns:
            The actions.
        """
        listed = {**account_org_key(member.user_id, org_id), "org_id": org_id, "joined_at": member.joined_at}
        return [
            (
                self.put_action(
                    {**member_key(org_id, member.user_id), **member.model_dump()},
                    condition="attribute_not_exists(PK)",
                ),
                Refusal.ALREADY_MEMBER,
            ),
            (self.put_action(listed), Refusal.CONFLICT),
        ]

    def _acts_in(self, user_id: str, org_id: str) -> GuardedAction:
        """Build the check that an account's users row names an org.

        Args:
            user_id: The account.
            org_id: The org.

        Returns:
            The action.
        """
        condition = Attr("org_id").eq(org_id)
        return self._users.condition_check({"id": user_id}, condition=condition), Refusal.CONFLICT

    def _rebind(self, user_id: str, *, old: str, new: str) -> GuardedAction:
        """Build the write that moves an account's users row to another org.

        Args:
            user_id: The account.
            old: The org the row must still name.
            new: The org to name.

        Returns:
            The action.
        """
        action = self._users.update_action(
            {"id": user_id},
            update_expression="SET #org = :new",
            expression_names={"#org": "org_id"},
            expression_values={":new": new, ":old": old},
            condition="#org = :old",
        )
        return action, Refusal.CONFLICT

    def _still_member(self, org_id: str, user_id: str, refusal: Refusal) -> GuardedAction:
        """Build the check that an account is still in an org.

        Args:
            org_id: The org.
            user_id: The account.
            refusal: Why the request is refused when it is not.

        Returns:
            The action.
        """
        return self.condition_check(member_key(org_id, user_id), condition="attribute_exists(PK)"), refusal

    def switch(self, user_id: str, *, old: str, new: str) -> None:
        """Move an account to another org it belongs to, checking the membership in the same transaction.

        Args:
            user_id: The account.
            old: The org its users row names until now.
            new: The org to act in.

        Raises:
            OrgRefusalError: `NOT_FOUND` when the account is not in the org, or `CONFLICT` when
                the account moved meanwhile.
        """
        self._commit([self._still_member(new, user_id, Refusal.NOT_FOUND), self._rebind(user_id, old=old, new=new)])

    def _count(self, org_id: str, *, members: int, owners: int, condition: str, **values: int) -> dict[str, Any]:
        """Build the write that moves the org's roster counts.

        Args:
            org_id: The org.
            members: How many members to add.
            owners: How many owners to add.
            condition: The condition, over `#members`, `#owners` and `:`-prefixed values.
            values: The condition's values by name, without the colon.

        Returns:
            The action.
        """
        names = {"#members": "members", "#owners": "owners"}
        return self.update_action(
            roster_key(org_id),
            update_expression="ADD #members :add_members, #owners :add_owners",
            expression_names=names,
            expression_values={
                ":add_members": members,
                ":add_owners": owners,
                **{f":{name}": value for name, value in values.items()},
            },
            condition=condition,
        )

    def _still_owner(self, org_id: str, user_id: str, refusal: Refusal = Refusal.OWNER_REQUIRED) -> GuardedAction:
        """Build the check that an account a change depends on still owns the org.

        Args:
            org_id: The org.
            user_id: The account.
            refusal: Why the request is refused when it does not.

        Returns:
            The action.
        """
        return (
            self.condition_check(member_key(org_id, user_id), condition=Attr("role").eq("owner")),
            refusal,
        )

    def start_roster(self, org_id: str, owner: Member) -> None:
        """Write the first membership of an org that has none.

        Args:
            org_id: The org.
            owner: The account whose users row names the org.

        Raises:
            OrgRefusalError: `CONFLICT` when the roster was started, or the account moved, meanwhile.
        """
        roster = {**roster_key(org_id), "members": 1, "owners": 1}
        self._commit(
            [
                (self.put_action(roster, condition="attribute_not_exists(PK)"), Refusal.CONFLICT),
                self._acts_in(owner.user_id, org_id),
                *self._membership_actions(org_id, owner),
            ]
        )

    def change_role(self, org_id: str, member: Member, role: Role, *, actor_id: str) -> Member:
        """Give a member another role, unless that leaves the org without an owner.

        Args:
            org_id: The org.
            member: The member as read.
            role: The other role.
            actor_id: The owner making the change.

        Returns:
            The member with the new role.

        Raises:
            OrgRefusalError: `LAST_OWNER` when the last owner would be demoted, `OWNER_REQUIRED`
                when the actor no longer owns the org, `CONFLICT` when the member changed meanwhile.
        """
        demoting = role == "member"
        actions: list[GuardedAction] = [
            (
                self._count(
                    org_id,
                    members=0,
                    owners=-1 if demoting else 1,
                    condition="#owners > :floor",
                    floor=1 if demoting else 0,
                ),
                Refusal.LAST_OWNER,
            ),
            (
                self.update_action(
                    member_key(org_id, member.user_id),
                    update_expression="SET #role = :new",
                    expression_names={"#role": "role"},
                    expression_values={":new": role, ":old": member.role},
                    condition="#role = :old",
                ),
                Refusal.CONFLICT,
            ),
        ]
        if actor_id != member.user_id:
            actions.append(self._still_owner(org_id, actor_id))
        self._commit(actions)
        return member.model_copy(update={"role": role})

    def remove(  # noqa: PLR0913
        self,
        org_id: str,
        member: Member,
        *,
        actor_id: str,
        acts_in: str | None,
        other_org: str | None,
        fresh_org: str,
    ) -> None:
        """Take a member out of the org and, when they act in it, move them to another.

        Args:
            org_id: The org.
            member: The member as read.
            actor_id: Who is removing them: an owner, or the member leaving.
            acts_in: The org on the member's users row, None when the account is gone.
            other_org: Another org the account belongs to, which it moves to if it acts in this one.
            fresh_org: The id of a new org, which it moves to when it belongs to no other.

        Raises:
            OrgRefusalError: `LAST_OWNER` when they are the last owner, `OWNER_REQUIRED` when the
                actor no longer owns the org, `CONFLICT` when anything read changed meanwhile.
        """
        owner = member.role == "owner"
        actions: list[GuardedAction] = [
            (
                self._count(
                    org_id,
                    members=-1,
                    owners=-1 if owner else 0,
                    condition="#owners > :floor",
                    floor=1 if owner else 0,
                ),
                Refusal.LAST_OWNER,
            ),
            (
                self.delete_action(member_key(org_id, member.user_id), condition=Attr("role").eq(member.role)),
                Refusal.CONFLICT,
            ),
            (self.delete_action(account_org_key(member.user_id, org_id)), Refusal.CONFLICT),
        ]
        if acts_in == org_id:
            actions.append(self._rebind(member.user_id, old=org_id, new=other_org or fresh_org))
            if other_org is not None:
                actions.append(self._still_member(other_org, member.user_id, Refusal.CONFLICT))
        elif acts_in is not None:
            actions.append(self._acts_in(member.user_id, acts_in))
        if actor_id != member.user_id:
            actions.append(self._still_owner(org_id, actor_id))
        self._commit(actions)

    def invites(self, org_id: str, *, now: datetime) -> list[Invite]:
        """List the org's invites whose link still works, oldest first.

        DynamoDB deletes expired items late, so expiry is checked here too.

        Args:
            org_id: The org.
            now: The current time.

        Returns:
            The pending invites.
        """
        condition = Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(INVITE_PREFIX)
        pages = self.query_pages(condition, consistent=True)
        found = [_invite_from(item) for item in self.iter_all(pages, reason="completeness-check")]
        return [stored.invite for stored in found if stored.expires_epoch > now.timestamp()]

    def invite(self, org_id: str, invite_id: str, *, now: datetime) -> StoredInvite | None:
        """Read one invite whose link still works.

        Args:
            org_id: The org.
            invite_id: The invite.
            now: The current time.

        Returns:
            The invite, or None when the org holds none by that id or it expired.
        """
        item = self.get(invite_key(org_id, invite_id), consistent=True)
        stored = _invite_from(item) if item is not None else None
        return stored if stored is not None and stored.expires_epoch > now.timestamp() else None

    def put_invite(self, org_id: str, invite: Invite, *, token_hash: str, expires: datetime) -> None:
        """Store a new invite, provided its sender still owns the org.

        Args:
            org_id: The org.
            invite: The invite.
            token_hash: The SHA-256 of its link's secret.
            expires: When the link stops working.

        Raises:
            OrgRefusalError: `OWNER_REQUIRED` when the sender was demoted or removed meanwhile, or
                `CONFLICT` when their membership was being written.
        """
        fields = invite.model_dump(exclude_none=True)
        key = invite_key(org_id, invite.invite_id)
        stored = self.put_action({**fields, **key, "token_hash": token_hash, "expires_at": ttl_at(expires)})
        self._commit([(stored, Refusal.CONFLICT), self._still_owner(org_id, invite.invited_by)])

    def renew_invite(self, org_id: str, stored: StoredInvite, *, token_hash: str, expires: datetime) -> None:
        """Replace an invite's link, so the one before it stops working.

        Args:
            org_id: The org.
            stored: The invite as read.
            token_hash: The SHA-256 of the new link's secret.
            expires: When the new link stops working.

        Raises:
            OrgRefusalError: `CONFLICT` when the invite was accepted, revoked or renewed meanwhile.
        """
        try:
            self.update(
                invite_key(org_id, stored.invite.invite_id),
                update_expression="SET #hash = :hash, #expires = :expires",
                expression_names={"#hash": "token_hash", "#expires": "expires_at"},
                expression_values={":hash": token_hash, ":expires": ttl_at(expires), ":old": stored.token_hash},
                condition="#hash = :old",
            )
        except ConditionFailed as error:
            raise OrgRefusalError(Refusal.CONFLICT) from error

    def mark_invite_sent(self, org_id: str, invite_id: str, *, token_hash: str, sent_at: str) -> None:
        """Record when an invite's latest link was emailed, unless the invite has gone since.

        Args:
            org_id: The org.
            invite_id: The invite.
            token_hash: The link's hash.
            sent_at: When it was emailed.
        """
        try:
            self.update(
                invite_key(org_id, invite_id),
                update_expression="SET #sent = :sent",
                expression_names={"#sent": "last_sent_at", "#hash": "token_hash"},
                expression_values={":sent": sent_at, ":hash": token_hash},
                condition="#hash = :hash",
            )
        except ConditionFailed:
            return

    def revoke_invite(self, org_id: str, invite_id: str) -> bool:
        """Delete an invite, so its link stops working.

        Args:
            org_id: The org.
            invite_id: The invite.

        Returns:
            True when deleted, False when the org holds none by that id.
        """
        try:
            self.delete(invite_key(org_id, invite_id), condition="attribute_exists(PK)")
        except ConditionFailed:
            return False
        return True

    def start_mail_cooldown(self, org_id: str, address: str, *, now: datetime, until: datetime) -> int | None:
        """Start the wait before an address may be emailed another of the org's invites.

        Args:
            org_id: The org.
            address: The address.
            now: The current time.
            until: When the wait ends.

        Returns:
            None when started, or the whole seconds left of a wait already running.
        """
        key = invite_mail_key(org_id, address)
        free = Attr("PK").not_exists() | Attr("expires_at").lte(int(now.timestamp()))
        try:
            self.put({**key, "expires_at": ttl_at(until)}, condition=free)
        except ConditionFailed:
            running = self.get(key, consistent=True)
            ends = int(running["expires_at"]) if running is not None else 0
            return max(1, ceil(ends - now.timestamp()))
        return None

    def clear_mail_cooldown(self, org_id: str, address: str) -> None:
        """End the wait after an email that certainly did not go out.

        Args:
            org_id: The org.
            address: The address.
        """
        self.delete(invite_mail_key(org_id, address))

    def accept(  # noqa: PLR0913
        self, org_id: str, stored: StoredInvite, member: Member, *, acts_in: str, max_seats: int | None, now: datetime
    ) -> None:
        """Use up an invite: add the member and move their account to the org.

        Args:
            org_id: The org.
            stored: The invite as read.
            member: The membership it grants.
            acts_in: The org the account acts in until now.
            max_seats: The most members the plan allows, None for no limit.
            now: The current time.

        Raises:
            OrgRefusalError: `INVALID_INVITE` when it was used, revoked, renewed or expired
                meanwhile or its sender no longer owns the org, `ALREADY_MEMBER`, `SEAT_LIMIT`
                when the org is full, or `CONFLICT` when the account moved meanwhile.
        """
        seats: dict[str, int] = {"floor": 0} if max_seats is None else {"floor": 0, "seats": max_seats}
        condition = "#owners > :floor" if max_seats is None else "#owners > :floor AND #members < :seats"
        used = self.delete_action(
            invite_key(org_id, stored.invite.invite_id),
            condition=Attr("token_hash").eq(stored.token_hash) & Attr("expires_at").gt(int(now.timestamp())),
        )
        owners = 1 if member.role == "owner" else 0
        self._commit(
            [
                (used, Refusal.INVALID_INVITE),
                self._still_owner(org_id, stored.invite.invited_by, Refusal.INVALID_INVITE),
                *self._membership_actions(org_id, member),
                (self._count(org_id, members=1, owners=owners, condition=condition, **seats), Refusal.SEAT_LIMIT),
                self._rebind(member.user_id, old=acts_in, new=org_id),
            ]
        )


def org_repository(settings: Settings) -> OrgRepository:
    """Return the org repository for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return OrgRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
