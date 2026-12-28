"""Why an org membership request is refused."""

from __future__ import annotations

from enum import StrEnum


class Refusal(StrEnum):
    """The machine-readable code of each refusal, as the API answers it."""

    NOT_A_MEMBER = "NOT_A_MEMBER"
    OWNER_REQUIRED = "OWNER_REQUIRED"
    NOT_FOUND = "NOT_FOUND"
    LAST_OWNER = "LAST_OWNER"
    CONFLICT = "CONFLICT"
    ALREADY_MEMBER = "ALREADY_MEMBER"
    ALREADY_INVITED = "ALREADY_INVITED"
    TOO_MANY_INVITES = "TOO_MANY_INVITES"
    SEAT_LIMIT = "PLAN_LIMIT_EXCEEDED"
    INVALID_EMAIL = "INVALID_EMAIL"
    RECIPIENT_COMPLAINED = "RECIPIENT_COMPLAINED"
    INVALID_INVITE = "INVALID_INVITE"
    WRONG_ACCOUNT = "WRONG_ACCOUNT"
    RESEND_COOLDOWN = "RESEND_COOLDOWN"
    EMAIL_CAP_REACHED = "EMAIL_CAP_REACHED"
    EMAIL_SEND_FAILED = "EMAIL_SEND_FAILED"
    EMAIL_UNAVAILABLE = "EMAIL_UNAVAILABLE"


class OrgRefusalError(Exception):
    """A membership request that is not allowed, or that lost a race."""

    def __init__(self, refusal: Refusal, *, retry_after: int | None = None) -> None:
        """Record why.

        Args:
            refusal: The reason.
            retry_after: Whole seconds until a retry may succeed, when that is known.
        """
        super().__init__(refusal.value)
        self.refusal = refusal
        self.retry_after = retry_after
