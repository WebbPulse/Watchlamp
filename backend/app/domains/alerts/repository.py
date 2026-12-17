"""Org-keyed storage for alert sinks and the outcome of each delivery to them.

A sink is `ORG#<org>` / `SINK#<id>`: its public configuration as JSON and each secret
sealed beside it, so no secret is ever written in plaintext. The outcome of delivering an
incident to a sink is one item per change kind in the incident's side partition,
`ORG#<org>#INC#<incident>` / `SINK#<sink>#<kind>`, written field by field so retries never
clobber the incident item, and a late trigger never overwrites a delivered resolve.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import ConditionFailed, Repository, now_iso
from webbpulse.identity.crypto import SealedSecret

from app.db import TABLE
from app.domains.alerts.records import DELIVERY_KINDS, AlertSink, DeliveryRecord, StoredSink
from app.domains.incidents.repository import org_pk, updates_pk

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.domains.alerts.records import DeliveryKind, DeliveryStatus, SinkType
    from app.settings import Settings

SINK_PREFIX: Final = "SINK#"
CONFIG_ATTRIBUTE: Final = "config_json"
SEALED_ATTRIBUTE: Final = "sealed_secrets"
SEALED_VALUE_PREFIX: Final = "value"
MAX_SINKS_PER_ORG: Final = 100
"""The most sinks an org's dispatch reads; the create path refuses past it."""


class SinkConflictError(Exception):
    """A write lost a race: the sink changed or vanished since the caller read it."""


class SinkLimitExceededError(Exception):
    """The org already holds the most sinks it may."""


def sink_key(org_id: str, sink_id: str) -> dict[str, str]:
    """Return the primary key of one sink.

    Args:
        org_id: The org that owns it.
        sink_id: The sink.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{SINK_PREFIX}{sink_id}"}


def delivery_prefix(sink_id: str) -> str:
    """Return the sort key prefix shared by every delivery record of one sink.

    Args:
        sink_id: The sink.

    Returns:
        `SINK#<sink>#`.
    """
    return f"{SINK_PREFIX}{sink_id}#"


def delivery_key(org_id: str, incident_id: str, sink_id: str, kind: DeliveryKind) -> dict[str, str]:
    """Return the primary key of one incident's delivery record for one sink and change kind.

    Args:
        org_id: The org that owns both.
        incident_id: The incident.
        sink_id: The sink.
        kind: The change.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": updates_pk(org_id, incident_id), "SK": f"{delivery_prefix(sink_id)}{kind}"}


def _to_item(stored: StoredSink) -> dict[str, Any]:
    """Render a sink and its sealed secrets as a table item.

    Args:
        stored: The sink and its sealed secrets.

    Returns:
        The item, keyed under the sink's org.
    """
    sink = stored.sink
    item: dict[str, Any] = sink.model_dump(mode="json", exclude={"config", "secrets_set", "disabled_reason"})
    item.update(sink_key(sink.org_id, sink.sink_id))
    item[CONFIG_ATTRIBUTE] = json.dumps(sink.config, sort_keys=True, separators=(",", ":"))
    if sink.disabled_reason is not None:
        item["disabled_reason"] = sink.disabled_reason
    if stored.sealed:
        item[SEALED_ATTRIBUTE] = {name: sealed.to_fields(SEALED_VALUE_PREFIX) for name, sealed in stored.sealed.items()}
    return item


def _sealed(item: Mapping[str, Any]) -> dict[str, SealedSecret]:
    """Read the sealed secrets back from a table item.

    Args:
        item: The stored item.

    Returns:
        Each complete sealed secret, by field name.
    """
    stored: object = item.get(SEALED_ATTRIBUTE)
    if not isinstance(stored, dict):
        return {}
    sealed: dict[str, SealedSecret] = {}
    for name, fields in stored.items():
        value = SealedSecret.from_fields(fields, SEALED_VALUE_PREFIX) if isinstance(fields, dict) else None
        if value is not None:
            sealed[str(name)] = value
    return sealed


def _from_item(item: Mapping[str, Any]) -> StoredSink:
    """Read a sink and its sealed secrets back from a table item.

    Args:
        item: The stored item.

    Returns:
        The stored sink.
    """
    sealed = _sealed(item)
    sink = AlertSink(
        sink_id=str(item["sink_id"]),
        org_id=str(item["org_id"]),
        name=str(item["name"]),
        type=item["type"],
        enabled=bool(item["enabled"]),
        config=json.loads(str(item[CONFIG_ATTRIBUTE])),
        secrets_set=tuple(sorted(sealed)),
        disabled_reason=str(item["disabled_reason"]) if item.get("disabled_reason") is not None else None,
        version=int(item["version"]),
        created_at=str(item["created_at"]),
        updated_at=str(item["updated_at"]),
    )
    return StoredSink(sink=sink, sealed=sealed)


def _record_from_item(item: Mapping[str, Any]) -> DeliveryRecord:
    """Read a delivery record back from a table item.

    Args:
        item: The stored item.

    Returns:
        The record.
    """
    fields = {name: value for name, value in item.items() if name in DeliveryRecord.model_fields}
    fields["attempts"] = int(item.get("attempts", 0))
    return DeliveryRecord.model_validate(fields)


class AlertSinkRepository(Repository):
    """Alert sinks and their delivery records, on the single table."""

    logical_name = TABLE

    def find(self, org_id: str, sink_id: str) -> StoredSink | None:
        """Read one of the org's sinks with its sealed secrets.

        Args:
            org_id: The org.
            sink_id: The sink.

        Returns:
            The stored sink, or None when the org holds no sink by that id.
        """
        item = self.get(sink_key(org_id, sink_id), consistent=True)
        return _from_item(item) if item is not None else None

    def all_for(self, org_id: str) -> list[StoredSink]:
        """Read every one of the org's sinks, oldest first.

        Args:
            org_id: The org.

        Returns:
            The stored sinks, at most `MAX_SINKS_PER_ORG`.
        """
        items = self.iter_all(
            self.query_pages(Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(SINK_PREFIX)),
            reason="completeness-check",
            max_items=MAX_SINKS_PER_ORG,
        )
        return [_from_item(item) for item in items]

    def enabled_for(self, org_id: str) -> list[StoredSink]:
        """Read the org's enabled sinks.

        Args:
            org_id: The org.

        Returns:
            The enabled sinks, oldest first.
        """
        return [stored for stored in self.all_for(org_id) if stored.sink.enabled]

    def create(self, stored: StoredSink) -> None:
        """Store a new sink, refusing one past the per-org limit.

        Args:
            stored: The sink and its sealed secrets.

        Raises:
            SinkLimitExceededError: When the org already holds `MAX_SINKS_PER_ORG` sinks.
            SinkConflictError: When a sink with that id already exists.
        """
        if len(self.all_for(stored.sink.org_id)) >= MAX_SINKS_PER_ORG:
            raise SinkLimitExceededError
        try:
            self.put(_to_item(stored), condition="attribute_not_exists(PK)")
        except ConditionFailed as error:
            raise SinkConflictError from error

    def replace(self, stored: StoredSink, *, expected_version: int) -> None:
        """Overwrite a sink only if it still carries the version the caller read.

        Args:
            stored: The sink's new state, carrying its next version.
            expected_version: The version the caller's change was based on.

        Raises:
            SinkConflictError: When the stored version differs or the sink is gone.
        """
        try:
            self.put(_to_item(stored), condition=Attr("version").eq(expected_version))
        except ConditionFailed as error:
            raise SinkConflictError from error

    def remove(self, org_id: str, sink_id: str) -> bool:
        """Delete one of the org's sinks.

        Args:
            org_id: The org.
            sink_id: The sink.

        Returns:
            True when the sink existed and was deleted, False when it was absent.
        """
        try:
            self.delete(sink_key(org_id, sink_id), condition="attribute_exists(PK)")
        except ConditionFailed:
            return False
        return True

    def disable(self, org_id: str, sink_id: str, reason: str) -> bool:
        """Turn a sink off because delivering to it cannot succeed, recording why.

        Args:
            org_id: The org.
            sink_id: The sink.
            reason: Why, without any secret.

        Returns:
            True when the sink existed and was disabled, False when it was absent.
        """
        try:
            self.update(
                sink_key(org_id, sink_id),
                update_expression="SET #enabled = :false, #reason = :reason, #updated = :now ADD #version :one",
                expression_names={
                    "#enabled": "enabled",
                    "#reason": "disabled_reason",
                    "#updated": "updated_at",
                    "#version": "version",
                },
                expression_values={":false": False, ":reason": reason, ":now": now_iso(), ":one": 1},
                condition="attribute_exists(PK)",
            )
        except ConditionFailed:
            return False
        return True

    def replace_secrets(self, org_id: str, sink_id: str, sealed: Mapping[str, SealedSecret]) -> bool:
        """Overwrite some of a sink's sealed secrets in place, keeping the rest and its config.

        The version is bumped, so a tenant's change written against the old secrets is
        refused rather than putting them back.

        Args:
            org_id: The org.
            sink_id: The sink.
            sealed: The new sealed values, by field.

        Returns:
            True when the sink existed with sealed secrets and was changed, False otherwise.
        """
        names = {"#sealed": SEALED_ATTRIBUTE, "#updated": "updated_at", "#version": "version"}
        values: dict[str, Any] = {":now": now_iso(), ":one": 1}
        assignments = ["#updated = :now"]
        for index, (name, secret) in enumerate(sorted(sealed.items())):
            names[f"#field{index}"] = name
            values[f":field{index}"] = secret.to_fields(SEALED_VALUE_PREFIX)
            assignments.append(f"#sealed.#field{index} = :field{index}")
        try:
            self.update(
                sink_key(org_id, sink_id),
                update_expression=f"SET {', '.join(assignments)} ADD #version :one",
                expression_names=names,
                expression_values=values,
                condition="attribute_exists(PK) AND attribute_exists(#sealed)",
            )
        except ConditionFailed:
            return False
        return True

    def record_delivery(  # noqa: PLR0913
        self,
        org_id: str,
        incident_id: str,
        *,
        sink_id: str,
        sink_type: SinkType,
        kind: DeliveryKind,
        status: DeliveryStatus,
        external_id: str | None = None,
        detail: str | None = None,
    ) -> DeliveryRecord:
        """Record how an attempt to deliver one kind of incident change to a sink ended.

        Each kind keeps its own status and attempts. The first external id the far end
        gives for a kind is kept, so later changes can refer to it.

        Args:
            org_id: The org.
            incident_id: The incident.
            sink_id: The sink.
            sink_type: Where the sink delivers.
            kind: The change attempted.
            status: How the attempt ended.
            external_id: The id the far end gave, if any.
            detail: Why it did not deliver, without any secret.

        Returns:
            The record as it now stands.
        """
        names = {
            "#incident": "incident_id",
            "#sink": "sink_id",
            "#type": "sink_type",
            "#kind": "kind",
            "#status": "status",
            "#detail": "detail",
            "#updated": "updated_at",
            "#attempts": "attempts",
        }
        values: dict[str, Any] = {
            ":incident": incident_id,
            ":sink": sink_id,
            ":type": sink_type,
            ":kind": kind,
            ":status": status,
            ":detail": detail,
            ":updated": now_iso(),
            ":one": 1,
        }
        assignments = [
            "#incident = :incident",
            "#sink = :sink",
            "#type = :type",
            "#kind = :kind",
            "#status = :status",
            "#detail = :detail",
            "#updated = :updated",
        ]
        if external_id is not None:
            names["#external"] = "external_id"
            values[":external"] = external_id
            assignments.append("#external = if_not_exists(#external, :external)")
        item = self.update(
            delivery_key(org_id, incident_id, sink_id, kind),
            update_expression=f"SET {', '.join(assignments)} ADD #attempts :one",
            expression_names=names,
            expression_values=values,
            return_values="ALL_NEW",
        )
        return _record_from_item(item or {})

    def delivery(self, org_id: str, incident_id: str, sink_id: str, kind: DeliveryKind) -> DeliveryRecord | None:
        """Read the delivery record of one incident for one sink and change kind.

        Args:
            org_id: The org.
            incident_id: The incident.
            sink_id: The sink.
            kind: The change.

        Returns:
            The record, or None when that change was not attempted yet.
        """
        item = self.get(delivery_key(org_id, incident_id, sink_id, kind), consistent=True)
        return _record_from_item(item) if item is not None else None

    def sink_deliveries(self, org_id: str, incident_id: str, sink_id: str) -> dict[DeliveryKind, DeliveryRecord]:
        """Read every delivery record of one incident for one sink, in one consistent query.

        Args:
            org_id: The org.
            incident_id: The incident.
            sink_id: The sink.

        Returns:
            The record of each change kind attempted, by kind.
        """
        items = self.iter_all(
            self.query_pages(
                Key("PK").eq(updates_pk(org_id, incident_id)) & Key("SK").begins_with(delivery_prefix(sink_id)),
                consistent=True,
            ),
            reason="completeness-check",
        )
        records = (_record_from_item(item) for item in items)
        return {record.kind: record for record in records}

    def deliveries(self, org_id: str, incident_id: str) -> list[DeliveryRecord]:
        """Read every delivery record of one incident.

        Args:
            org_id: The org.
            incident_id: The incident.

        Returns:
            One record per sink and change kind attempted, by sink id then kind.
        """
        items = self.iter_all(
            self.query_pages(Key("PK").eq(updates_pk(org_id, incident_id)) & Key("SK").begins_with(SINK_PREFIX)),
            reason="completeness-check",
            max_items=MAX_SINKS_PER_ORG * len(DELIVERY_KINDS),
        )
        return [_record_from_item(item) for item in items]


def alert_sink_repository(settings: Settings) -> AlertSinkRepository:
    """Return the alert sink repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return AlertSinkRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
