"""Sealing and opening monitor header values, bound to the org, monitor and header."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from webbpulse.identity.crypto import EnvelopeDecryptionFailed

from app.domains.monitors.models import REDACTED
from app.domains.monitors.secrets import MissingHeaderValueError, header_context, seal_headers
from tests.domains.monitors.conftest import ORG_A, ORG_B

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.monitors.secrets import MonitorHeaderOpener

MONITOR = "mon-1"


def test_header_context_names_org_monitor_and_header() -> None:
    """The context is the org, the monitor and the header name, in that order."""
    assert header_context(ORG_A, MONITOR, "Authorization") == f"{ORG_A}#{MONITOR}#Authorization"


def test_a_sealed_header_round_trips(envelope: SecretEnvelope) -> None:
    """A value sealed for a header opens to the same bytes under the same context."""
    sealed = seal_headers(envelope, {"Authorization": "Bearer s3cret"}, org_id=ORG_A, monitor_id=MONITOR, stored={})

    opened = envelope.open(sealed["Authorization"], context=header_context(ORG_A, MONITOR, "Authorization"))

    assert opened == b"Bearer s3cret"
    assert "s3cret" not in repr(sealed)


@pytest.mark.parametrize(
    ("org_id", "monitor_id", "header"),
    [(ORG_B, MONITOR, "Authorization"), (ORG_A, "mon-2", "Authorization"), (ORG_A, MONITOR, "X-Other")],
    ids=["wrong-org", "wrong-monitor", "wrong-header"],
)
def test_opening_under_another_context_fails(
    envelope: SecretEnvelope, org_id: str, monitor_id: str, header: str
) -> None:
    """A sealed value moved to another org, monitor or header does not open."""
    sealed = seal_headers(envelope, {"Authorization": "Bearer s3cret"}, org_id=ORG_A, monitor_id=MONITOR, stored={})

    with pytest.raises(EnvelopeDecryptionFailed):
        envelope.open(sealed["Authorization"], context=header_context(org_id, monitor_id, header))


def test_a_redacted_value_keeps_the_stored_seal(envelope: SecretEnvelope) -> None:
    """Echoing the redaction marker keeps the stored sealed value; dropped headers go."""
    stored = seal_headers(
        envelope, {"Authorization": "Bearer s3cret", "X-Old": "gone"}, org_id=ORG_A, monitor_id=MONITOR, stored={}
    )

    sealed = seal_headers(
        envelope, {"Authorization": REDACTED, "X-New": "fresh"}, org_id=ORG_A, monitor_id=MONITOR, stored=stored
    )

    assert sealed["Authorization"] is stored["Authorization"]
    assert set(sealed) == {"Authorization", "X-New"}


def test_a_redacted_value_with_nothing_stored_is_refused(envelope: SecretEnvelope) -> None:
    """The redaction marker cannot be sealed as a literal value."""
    with pytest.raises(MissingHeaderValueError, match="X-Unknown"):
        seal_headers(envelope, {"X-Unknown": REDACTED}, org_id=ORG_A, monitor_id=MONITOR, stored={})


def test_the_opener_answers_none_for_another_orgs_monitor(
    create: Callable[..., dict[str, Any]], opener: MonitorHeaderOpener
) -> None:
    """The prober's opener reads within the org it is given, so another org's id is absent."""
    monitor_id = create()["monitor_id"]

    assert opener.check_for(ORG_B, monitor_id) is None
