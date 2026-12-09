"""Watchlamp's envelopes for customer secrets, and where their master key comes from.

Each kind of secret gets its own purpose, so a value sealed for one can never be opened as
another. Callers hold the `SecretEnvelope` protocol, never a concrete envelope, so the
master key envelope can be swapped for a KMS-backed one behind the same type.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache
from typing import TYPE_CHECKING, Final

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr
from webbpulse.identity.crypto import MasterKeySource, PurposeEnvelope, SecretEnvelope

if TYPE_CHECKING:
    from mypy_boto3_secretsmanager import SecretsManagerClient

    from app.settings import Settings

_log = logging.getLogger(__name__)


class SecretsManagerMasterKey:
    """A master key source that reads one Secrets Manager string secret, once per process.

    The read happens on the first seal or open, never at construction, and only a
    successful read is kept. A missing secret, an unset value or a failed read answers
    None, which the envelope turns into `MasterKeyUnavailable` rather than plaintext.
    """

    def __init__(self, secret_id: str, *, client: SecretsManagerClient | None = None) -> None:
        """Bind the source to its secret.

        Args:
            secret_id: The secret's name or ARN.
            client: A Secrets Manager client, or None to create one on first use.
        """
        self._secret_id = secret_id
        self._client = client
        self._value: SecretStr | None = None
        self._lock = threading.Lock()

    def _secrets_client(self) -> SecretsManagerClient:
        """Return the injected client, or a default one created on first use.

        Returns:
            The client.
        """
        if self._client is None:
            import boto3  # noqa: PLC0415

            client: SecretsManagerClient = boto3.client("secretsmanager")
            self._client = client
        return self._client

    def __call__(self) -> SecretStr | None:
        """Return the master key, reading it from Secrets Manager the first time.

        Returns:
            The master key, or None when it cannot be read or holds no value.
        """
        with self._lock:
            if self._value is not None:
                return self._value
            try:
                response = self._secrets_client().get_secret_value(SecretId=self._secret_id)
            except (BotoCoreError, ClientError):
                _log.exception("Failed to read the envelope master key from %s", self._secret_id)
                return None
            raw = response.get("SecretString")
            if not isinstance(raw, str) or not raw:
                return None
            self._value = SecretStr(raw)
            return self._value


@lru_cache(maxsize=8)
def _secrets_manager_source(secret_id: str) -> SecretsManagerMasterKey:
    """Return the process-wide source for one secret, so its value is read only once.

    Args:
        secret_id: The secret's name or ARN.

    Returns:
        The cached source.
    """
    return SecretsManagerMasterKey(secret_id)


def master_key_source(settings: Settings) -> MasterKeySource:
    """Return where the envelope master key comes from for the given settings.

    Secrets Manager wins when a secret is named. Otherwise the locally configured key is
    used, which is how local runs and tests get one; where neither is set every seal and
    open raises `MasterKeyUnavailable`.

    Args:
        settings: The settings naming the secret or carrying a local key.

    Returns:
        The master key source.
    """
    if settings.envelope_master_secret_id:
        return _secrets_manager_source(settings.envelope_master_secret_id)
    local_key = settings.envelope_master_key
    return lambda: local_key


def reset_master_key_cache() -> None:
    """Drop every cached master key source, for tests and a key rotation."""
    _secrets_manager_source.cache_clear()


def purpose_envelope(master: SecretStr | MasterKeySource, purpose: str) -> SecretEnvelope:
    """Return the envelope sealing one purpose's secrets under the master key.

    Args:
        master: The master key, or a source read on every seal and open.
        purpose: The purpose name, one per kind of secret.

    Returns:
        The envelope, typed as the protocol so callers never depend on its key source.
    """
    return PurposeEnvelope.for_purpose(master, purpose)


CONTEXT_SEPARATOR: Final = "#"
"""Joins the parts of a context, as in `org#monitor#header`."""


def context(*parts: str) -> str:
    """Join a secret's owning identifiers into the context it is bound to.

    Only the last part may contain the separator, so no two owners can share a context.

    Args:
        parts: The identifiers, outermost first, such as an org id and a monitor id.

    Returns:
        The context.

    Raises:
        ValueError: When there are no parts, a part is empty, or a part before the last
            contains the separator.
    """
    if not parts or not all(parts):
        msg = "a context needs at least one part and no empty ones"
        raise ValueError(msg)
    if any(CONTEXT_SEPARATOR in part for part in parts[:-1]):
        msg = f"only a context's last part may contain {CONTEXT_SEPARATOR!r}"
        raise ValueError(msg)
    return CONTEXT_SEPARATOR.join(parts)
