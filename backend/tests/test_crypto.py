"""The envelope master key source and context building."""

from __future__ import annotations

from typing import TYPE_CHECKING

import boto3
import pytest
from moto import mock_aws
from pydantic import SecretStr
from webbpulse.identity.crypto import MasterKeyUnavailable

from app.crypto import (
    SecretsManagerMasterKey,
    context,
    master_key_source,
    purpose_envelope,
    reset_master_key_cache,
)
from app.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Iterator

MASTER_KEY_ID = "watchlamp/test/envelope-master"


@pytest.fixture
def secrets_manager(aws_credentials: None) -> Iterator[None]:
    """Mock Secrets Manager and drop any cached master key source around the test.

    Args:
        aws_credentials: The package fixture that sets fake credentials.

    Yields:
        Nothing; AWS is mocked while the test runs.
    """
    _ = aws_credentials
    reset_master_key_cache()
    with mock_aws():
        yield
    reset_master_key_cache()


def test_the_secret_is_read_once(secrets_manager: None) -> None:
    """The master key is read on first use and kept, so a later rotation needs a restart."""
    client = boto3.client("secretsmanager", region_name="us-west-2")
    client.create_secret(Name=MASTER_KEY_ID, SecretString="first-master-key")
    source = SecretsManagerMasterKey(MASTER_KEY_ID, client=client)

    first = source()
    client.put_secret_value(SecretId=MASTER_KEY_ID, SecretString="second-master-key")

    assert first is not None
    assert first.get_secret_value() == "first-master-key"
    assert source() is first
    _ = secrets_manager


def test_a_failed_read_logs_without_naming_the_secret(secrets_manager: None, caplog: pytest.LogCaptureFixture) -> None:
    """A Secrets Manager failure is logged without the secret's name or ARN, and yields no key."""
    client = boto3.client("secretsmanager", region_name="us-west-2")
    source = SecretsManagerMasterKey(MASTER_KEY_ID, client=client)

    with caplog.at_level("ERROR", logger="app.crypto"):
        assert source() is None

    assert [record.getMessage() for record in caplog.records] == [
        "Failed to read the envelope master key from Secrets Manager",
    ]
    _ = secrets_manager


def test_a_secret_without_a_value_leaves_the_envelope_unavailable(secrets_manager: None) -> None:
    """A declared secret nobody has populated makes sealing fail, never fall back to plaintext."""
    client = boto3.client("secretsmanager", region_name="us-west-2")
    client.create_secret(Name=MASTER_KEY_ID)
    envelope = purpose_envelope(SecretsManagerMasterKey(MASTER_KEY_ID, client=client), "test-purpose")

    with pytest.raises(MasterKeyUnavailable):
        envelope.seal(b"value", context="org-a")
    _ = secrets_manager


def test_settings_prefer_the_named_secret(secrets_manager: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """With a secret named, the local key is ignored and the secret's value is used."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    client = boto3.client("secretsmanager", region_name="us-west-2")
    client.create_secret(Name=MASTER_KEY_ID, SecretString="from-secrets-manager")
    settings = Settings(envelope_master_secret_id=MASTER_KEY_ID, envelope_master_key=SecretStr("local"))

    key = master_key_source(settings)()

    assert key is not None
    assert key.get_secret_value() == "from-secrets-manager"
    _ = secrets_manager


def test_settings_fall_back_to_the_local_key() -> None:
    """Without a secret named, the configured local key is the master key."""
    settings = Settings(envelope_master_key=SecretStr("local-key"))

    key = master_key_source(settings)()

    assert key is not None
    assert key.get_secret_value() == "local-key"


def test_context_joins_its_parts() -> None:
    """Parts join with `#`, and the last one may itself contain `#`."""
    assert context("org-a", "mon-1", "X-#") == "org-a#mon-1#X-#"


@pytest.mark.parametrize("parts", [(), ("org-a", ""), ("org#a", "linear")])
def test_context_refuses_ambiguous_parts(parts: tuple[str, ...]) -> None:
    """Empty parts, or a separator before the last part, could let two owners share a context."""
    with pytest.raises(ValueError, match="context"):
        context(*parts)
