"""Alert sinks as tenants write and read them, and the record of each delivery to one.

A sink's configuration is split in two at rest: the public part, which every read returns,
and its secrets (a webhook's URL and signing secret, an integration's token), which are
sealed and never leave the backend. A read names which secrets are set, never their values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

if TYPE_CHECKING:
    from webbpulse.identity.crypto import SealedSecret

SinkType = Literal["email", "webhook", "standupless", "linear"]
DeliveryKind = Literal["trigger", "update", "resolve"]
DeliveryStatus = Literal[
    "delivered", "skipped", "dropped_for_cap", "retrying", "rate_limited", "rejected", "sink_disabled"
]
RecipientStatus = Literal["pending", "confirmed"]
RecipientSinkStatus = Literal["pending", "confirmed", "unsubscribed"]
UnconfirmedReason = Literal["bounce", "complaint"]
RecipientAddress = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=254)]
SinkName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
SinkConfigBody = dict[str, JsonValue]

SINK_TYPES: Final[tuple[SinkType, ...]] = get_args(SinkType)
DELIVERY_KINDS: Final[tuple[DeliveryKind, ...]] = get_args(DeliveryKind)


class _Strict(BaseModel):
    """A model that refuses unknown fields."""

    model_config = ConfigDict(extra="forbid")


class SinkCreate(_Strict):
    """The body that adds an alert sink to the caller's org.

    Attributes:
        name: A label for the sink.
        type: Where it delivers.
        enabled: Whether incidents are delivered to it.
        config: The type's configuration, secrets included; validated by the type's plugin.
    """

    name: SinkName
    type: SinkType
    enabled: bool = True
    config: SinkConfigBody


class SinkUpdate(_Strict):
    """The body that changes an alert sink.

    Attributes:
        name: A new label, or None to keep it.
        enabled: Whether to deliver to it, or None to keep it. Enabling clears why it was
            disabled.
        config: A complete replacement configuration, or None to keep it. A secret it
            leaves out keeps its stored value.
        version: The sink version the change was written against.
    """

    name: SinkName | None = None
    enabled: bool | None = None
    config: SinkConfigBody | None = None
    version: int = Field(ge=1)


class AlertSink(BaseModel):
    """A stored alert sink, as every read returns it.

    Attributes:
        sink_id: The sink's id.
        org_id: The owning org.
        name: The label.
        type: Where it delivers.
        enabled: Whether incidents are delivered to it.
        config: The public part of its configuration.
        secrets_set: The names of the secrets stored for it, never their values.
        disabled_reason: Why delivery turned it off, None when a person did or it is enabled.
        version: Bumped on every change, for optimistic concurrency.
        created_at: When it was added.
        updated_at: When it last changed.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    sink_id: str
    org_id: str
    name: SinkName
    type: SinkType
    enabled: bool
    config: SinkConfigBody
    secrets_set: tuple[str, ...]
    disabled_reason: str | None = None
    version: int = Field(ge=1)
    created_at: str
    updated_at: str


class RecipientState(BaseModel):
    """Whether one recipient of an email sink receives its alerts yet.

    Attributes:
        address: The recipient, as the sink's configuration names it.
        status: `unsubscribed` once the recipient left the org's alert email, else `confirmed` once they
            followed a confirmation link, else `pending`.
        last_sent_at: When the latest confirmation email went out, None when none has.
        unconfirmed_reason: Why a pending recipient was taken off alert email: its server
            refused an email for good (`bounce`) or it reported one as spam (`complaint`).
            None when neither happened since it last confirmed.
        unconfirmed_at: When that was reported.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    address: str
    status: RecipientSinkStatus
    last_sent_at: str | None = None
    unconfirmed_reason: UnconfirmedReason | None = None
    unconfirmed_at: str | None = None


class EmailAlertSink(AlertSink):
    """An email alert sink, as every read returns it.

    Attributes:
        recipient_status: Each recipient's confirmation state, in configured order.
    """

    recipient_status: tuple[RecipientState, ...]


class RecipientResend(_Strict):
    """The body that asks for a recipient's confirmation email again.

    Attributes:
        address: The recipient, which the sink's configuration must name.
    """

    address: RecipientAddress


@dataclass(frozen=True, slots=True)
class StoredSink:
    """A sink with its sealed secrets, as only the backend sees it.

    Attributes:
        sink: The sink.
        sealed: Each sealed secret, by field name.
    """

    sink: AlertSink
    sealed: dict[str, SealedSecret] = field(default_factory=dict)


class DeliveryRecord(BaseModel):
    """The latest outcome of delivering one kind of incident change to one sink.

    Attributes:
        incident_id: The incident.
        sink_id: The sink.
        sink_type: Where the sink delivers.
        kind: The change this record tracks.
        status: How the latest attempt at that change ended.
        external_id: The id the sink's far end gave the first delivery of this change,
            such as an email message id, kept so later changes can refer to it.
        detail: Why an attempt did not deliver, without any secret.
        attempts: How many attempts have been made at this change.
        updated_at: When the latest attempt ended.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: str
    sink_id: str
    sink_type: SinkType
    kind: DeliveryKind
    status: DeliveryStatus
    external_id: str | None = None
    detail: str | None = None
    attempts: int = Field(ge=0)
    updated_at: str
