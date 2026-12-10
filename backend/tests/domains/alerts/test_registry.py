"""The sink registry: discovery of one module per type, and the sealing seam."""

from __future__ import annotations

import pytest
from pydantic import SecretStr
from webbpulse.identity.crypto import EnvelopeDecryptionFailed

from app.domains.alerts.registry import DuplicateSinkTypeError, SinkRegistry, discover_plugins
from app.domains.alerts.sealing import EnvelopeSinkSealer, sink_secret_context
from app.domains.alerts.sinks.email import SINK as EMAIL
from app.domains.alerts.sinks.linear import SINK as LINEAR
from app.domains.alerts.sinks.standupless import SINK as STANDUPLESS
from app.domains.alerts.sinks.webhook import SINK as WEBHOOK

MASTER = SecretStr("watchlamp-test-master-key-0123456789")


def test_discovery_registers_every_sink_module() -> None:
    """Email, Linear, Standupless and webhook register by existing as modules."""
    registry = SinkRegistry(discover_plugins())

    assert registry.types == ("email", "linear", "standupless", "webhook")
    assert registry.get("webhook") is WEBHOOK
    assert registry.get("standupless") is STANDUPLESS
    assert registry.get("linear") is LINEAR


def test_a_type_registered_twice_is_refused() -> None:
    """Two plugins claiming one type is a programming error caught at startup."""
    with pytest.raises(DuplicateSinkTypeError):
        SinkRegistry([EMAIL, EMAIL])


def test_secrets_are_bound_to_the_org_sink_and_field() -> None:
    """A sealed secret opens for its own sink and field, and for nothing else."""
    sealer = EnvelopeSinkSealer(MASTER)
    sealed = sealer.seal("webhook", org_id="org-a", sink_id="s-1", field="secret", value="whsec-123")

    assert sealer.open("webhook", org_id="org-a", sink_id="s-1", field="secret", sealed=sealed) == "whsec-123"
    assert "whsec" not in repr(sealed.to_fields("value"))
    assert sink_secret_context("org-a", "s-1", "secret") == "org-a#s-1#secret"
    for org_id, sink_id, field in (("org-b", "s-1", "secret"), ("org-a", "s-2", "secret"), ("org-a", "s-1", "url")):
        with pytest.raises(EnvelopeDecryptionFailed):
            sealer.open("webhook", org_id=org_id, sink_id=sink_id, field=field, sealed=sealed)


def test_each_sink_type_seals_under_its_own_purpose() -> None:
    """A webhook secret does not open as a Linear token, and email has nothing to seal."""
    sealer = EnvelopeSinkSealer(MASTER)
    sealed = sealer.seal("webhook", org_id="org-a", sink_id="s-1", field="token", value="v")

    with pytest.raises(EnvelopeDecryptionFailed):
        sealer.open("linear", org_id="org-a", sink_id="s-1", field="token", sealed=sealed)
    with pytest.raises(ValueError, match="no secrets"):
        sealer.seal("email", org_id="org-a", sink_id="s-1", field="x", value="v")
