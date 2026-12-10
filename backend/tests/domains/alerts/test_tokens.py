"""The alert sinks' token envelopes: one purpose per sink, bound to the installing org."""

from __future__ import annotations

import pytest
from pydantic import SecretStr
from webbpulse.identity.crypto import EnvelopeDecryptionFailed

from app.domains.alerts.tokens import (
    linear_token_context,
    linear_token_envelope,
    standupless_token_context,
    standupless_token_envelope,
)

MASTER = SecretStr("watchlamp-test-master-key-0123456789")


def test_contexts_name_the_org_and_the_sink() -> None:
    """Each token is bound to `<org>#<sink>`."""
    assert linear_token_context("org-a") == "org-a#linear"
    assert standupless_token_context("org-a") == "org-a#standupless"


def test_a_linear_token_round_trips() -> None:
    """A sealed Linear token opens to the same bytes for the same org."""
    envelope = linear_token_envelope(MASTER)

    sealed = envelope.seal(b"lin_oauth_s3cret", context=linear_token_context("org-a"))

    assert envelope.open(sealed, context=linear_token_context("org-a")) == b"lin_oauth_s3cret"
    assert "s3cret" not in repr(sealed.to_fields("token"))


def test_a_standupless_token_does_not_open_for_another_org() -> None:
    """A token sealed for one org fails to open under another org's context."""
    envelope = standupless_token_envelope(MASTER)
    sealed = envelope.seal(b"stup_s3cret", context=standupless_token_context("org-a"))

    with pytest.raises(EnvelopeDecryptionFailed):
        envelope.open(sealed, context=standupless_token_context("org-b"))


def test_a_token_does_not_open_as_the_other_sink() -> None:
    """The two sinks have separate purposes, so one sink's token never opens as the other's."""
    sealed = linear_token_envelope(MASTER).seal(b"lin_oauth_s3cret", context="org-a#shared")

    with pytest.raises(EnvelopeDecryptionFailed):
        standupless_token_envelope(MASTER).open(sealed, context="org-a#shared")
