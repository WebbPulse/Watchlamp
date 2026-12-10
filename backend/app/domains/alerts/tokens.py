"""Envelopes for the alert sinks' integration tokens.

A Linear or Standupless token grants write access to a customer's tracker, so it is sealed
under its own purpose and bound to the org that installed it. Install and refresh seal
through these envelopes; the delivery path opens with the org from the job, never the row.
A webhook's URL and signing secret are sealed under a purpose of their own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from app.crypto import context, purpose_envelope

if TYPE_CHECKING:
    from pydantic import SecretStr
    from webbpulse.identity.crypto import MasterKeySource, SecretEnvelope

LINEAR_SINK_PURPOSE: Final = "watchlamp-linear-token"
STANDUPLESS_SINK_PURPOSE: Final = "watchlamp-standupless-token"
WEBHOOK_SINK_PURPOSE: Final = "watchlamp-webhook-secret"
LINEAR_SINK: Final = "linear"
STANDUPLESS_SINK: Final = "standupless"


def linear_token_envelope(master: SecretStr | MasterKeySource) -> SecretEnvelope:
    """Return the envelope for Linear OAuth tokens.

    Args:
        master: The master key, or a source read on every seal and open.

    Returns:
        The envelope.
    """
    return purpose_envelope(master, LINEAR_SINK_PURPOSE)


def standupless_token_envelope(master: SecretStr | MasterKeySource) -> SecretEnvelope:
    """Return the envelope for Standupless API tokens.

    Args:
        master: The master key, or a source read on every seal and open.

    Returns:
        The envelope.
    """
    return purpose_envelope(master, STANDUPLESS_SINK_PURPOSE)


def webhook_secret_envelope(master: SecretStr | MasterKeySource) -> SecretEnvelope:
    """Return the envelope for webhook URLs and signing secrets.

    Args:
        master: The master key, or a source read on every seal and open.

    Returns:
        The envelope.
    """
    return purpose_envelope(master, WEBHOOK_SINK_PURPOSE)


def linear_token_context(org_id: str) -> str:
    """Return the context an org's Linear token is bound to.

    Args:
        org_id: The org that installed the sink.

    Returns:
        `<org_id>#linear`.
    """
    return context(org_id, LINEAR_SINK)


def standupless_token_context(org_id: str) -> str:
    """Return the context an org's Standupless token is bound to.

    Args:
        org_id: The org that installed the sink.

    Returns:
        `<org_id>#standupless`.
    """
    return context(org_id, STANDUPLESS_SINK)
